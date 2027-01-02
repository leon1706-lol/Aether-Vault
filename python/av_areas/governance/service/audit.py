"""The registry's audit trail: reading, exporting, checking its hash chain, anchoring and pruning it."""
from __future__ import annotations

import datetime
import json
import os

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts, rules

_UNREADABLE = "Registry unreachable — audit trail not readable."


def _client(context):
    return remote.registry(repository(context))


def _params(filters: contracts.AuditFilters) -> dict:
    found = {name: getattr(filters, name) for name in ("action", "action_prefix", "project_id", "username", "outcome",
                                                       "since", "until")}
    params = {name: value for name, value in found.items() if value}
    if filters.status_code is not None:
        params["status_code"] = filters.status_code
    return params


def listing(request: contracts.ListAudit, context) -> dict:
    client = _client(context)
    limit, offset = request.limit, request.offset
    params = dict(_params(request.filters), limit=limit)
    if request.cursor:
        params["cursor"] = request.cursor
    else:
        params["offset"] = offset
    body = remote.look(client, "/api/admin/audit", params=params, offline=_UNREADABLE) or {}
    entries = body.get("entries", [])
    return {"entries": entries, "total": body.get("total", len(entries)), "limit": limit, "offset": offset,
            "next_offset": (offset + limit) if offset + limit < body.get("total", 0) else None,
            "next_cursor": body.get("next_cursor")}


def export(request: contracts.ExportAudit, context) -> dict:
    """The filtered trail without pagination: into `out_path`, else returned as `content`."""
    client = _client(context)
    params = dict(_params(request.filters), format=request.fmt)
    try:
        resp = remote.send(client, "get", "/api/admin/audit/export", params=params)
    except Exception as exc:
        raise AVError("unreachable_queued", _UNREADABLE) from exc
    if resp.status_code != 200:
        raise AVError("validation", f"Export failed: HTTP {resp.status_code} {resp.text[:200]}")
    if request.out_path:
        with open(request.out_path, "wb") as f:
            f.write(resp.content)
        return {"bytes": len(resp.content), "path": request.out_path, "format": request.fmt}
    return {"bytes": len(resp.content), "format": request.fmt,
            "content": resp.content.decode("utf-8", errors="replace")}


def verify(request: contracts.VerifyAudit, context) -> dict:
    """The server's own check, or with `export_path` a recomputation here that does not trust the server's."""
    client = _client(context)
    if request.export_path:
        return _verify_export(client, request)
    body = remote.call(client, "get", "/api/admin/audit/verify", params={"since_id": request.since_id},
                       offline="Registry unreachable — audit chain not verifiable right now.", failed="Verify failed")
    if request.anchors_path:
        body["anchors"] = check_anchors(client, request.anchors_path)
        body["ok"] = body["ok"] and not body["anchors"]["mismatched"]
    return body


def _verify_export(client, request: contracts.VerifyAudit) -> dict:
    public_key_hex = request.public_key_hex
    if public_key_hex is None:  # the only optional round trip: the server's published key
        try:
            resp = remote.send(client, "get", "/api/admin/audit/public-key")
            if resp.status_code == 200:
                public_key_hex = resp.json().get("public_key")
        except Exception:
            pass  # the chain is still checked; only signatures are skipped
    with open(request.export_path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return rules.verify_export(rows, public_key_hex, request.expect_last_hash)


def check_anchors(client, path: str) -> dict:
    """Compares each recorded anchor with the registry's row. A row below the lowest remaining id was pruned by
    retention (expected); one inside the retained range that is missing or differs was tampered with."""
    verified = pruned = 0
    mismatched = []
    with open(path, encoding="utf-8") as f:
        anchors = [json.loads(line) for line in f if line.strip()]
    for anchor in anchors:
        row = remote.call(client, "get", "/api/admin/audit/anchor", params={"at_id": anchor["id"]},
                          failed="Anchor check failed")
        if row["id"] == anchor["id"] and row["chain_hash"] == anchor["chain_hash"]:
            verified += 1
        elif row["id"] is None and (row["min_id"] is None or anchor["id"] < row["min_id"]):
            pruned += 1
        else:
            mismatched.append({"id": anchor["id"], "recorded": anchor["chain_hash"], "found": row["chain_hash"]})
    return {"checked": len(anchors), "verified": verified, "pruned": pruned, "mismatched": mismatched}


def anchor(request: contracts.AnchorAudit, context) -> dict:
    """Appends the chain's current head to the anchors file, after checking the anchors already in it."""
    client = _client(context)
    head = remote.call(client, "get", "/api/admin/audit/anchor",
                       offline="Registry unreachable — no anchor recorded.", failed="Anchor failed")
    if head["id"] is None:
        raise AVError("validation", "The audit log is empty, so there is nothing to anchor.")
    path = request.anchors_path
    if os.path.exists(path) and os.path.getsize(path) and check_anchors(client, path)["mismatched"]:
        raise AVError("validation", "Refusing to anchor: existing anchors no longer match the registry "
                                    "(run `av audit verify --anchors`).")
    entry = {"id": head["id"], "chain_hash": head["chain_hash"],
             "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def prune(request: contracts.PruneAudit, context) -> dict:
    """`context.extra["confirm"](server_url)`, when given, may stop a real pruning."""
    client = _client(context)
    confirm = context.extra.get("confirm")
    if not request.dry_run and confirm and not confirm(client.server_url):
        return {"aborted": True}
    params: dict = {}
    if request.before_days is not None:
        params["before_days"] = request.before_days
    if request.dry_run:
        params["dry_run"] = "true"
    body = remote.call(client, "delete", "/api/admin/audit", params=params,
                       offline="Registry unreachable — audit trail not prunable right now.", failed="Prune failed")
    return {"deleted": body.get("deleted", 0), "would_delete": body.get("would_delete"), "dry_run": request.dry_run,
            "before_days": request.before_days}

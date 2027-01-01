"""Signed policy packs: an append-only, hash-chained publication log of promotion rules on the registry."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import casobj, remote
from av_engine.callsite import online, repository

from .. import contracts

_WHY = "policy packs are server-authoritative."


def publish(request: contracts.PublishPack, context) -> dict:
    root = repository(context)
    try:
        doc = json.loads(Path(request.file).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AVError("validation", f"{request.file} is not valid JSON: {exc}") from None
    if not isinstance(doc, dict):
        raise AVError("validation", "Policy pack document must be a JSON object.")
    if request.sign:
        sig = casobj.sign_object(doc, root)
        if sig:
            doc["signature"] = sig
    object_id = casobj.write_object(root, doc)

    _, cfg, client = online(context, _WHY)
    if not client.upload_object(casobj.object_path(root, object_id), object_id):
        raise AVError("unreachable_queued", "Failed to upload the policy pack object.")
    prev = remote.send(client, "get", "/api/policy-packs/latest", params={"project_id": cfg["project_id"]})
    prev_id = prev.json().get("id") if prev.status_code == 200 else None
    body = remote.call(client, "post", "/api/policy-packs", failed="Registry rejected the policy pack", json={
        "project_id": cfg["project_id"], "object_id": object_id, "prev_id": prev_id,
    })
    return {**body, "object_id": object_id, "prev_id": prev_id, "signed": request.sign and "signature" in doc}


def rollback(request: contracts.Nothing, context) -> dict:
    return restore_previous(context)


def restore_previous(context) -> dict:
    """Publish the previous pack's document again as the newest entry: the chain only grows, so a rollback is a new
    entry. No freeze check: `av incident rollback` calls this right after freezing."""
    _, cfg, client = online(context, _WHY)
    params = {"project_id": cfg["project_id"], "limit": 2}
    packs = (remote.look(client, "/api/policy-packs", params=params) or {}).get("policy_packs", [])
    if len(packs) < 2:
        return {"rolled_back": False, "reason": "no earlier policy pack to return to"}
    latest, previous = packs[0], packs[1]
    answer = remote.call(client, "post", "/api/policy-packs", failed="Registry rejected the policy pack rollback", json={
        "project_id": cfg["project_id"], "object_id": previous["object_id"], "prev_id": latest["id"]})
    return {"rolled_back": True, "pack_id": answer.get("id"), "restored_from": previous["id"], "replaced": latest["id"]}


def _pack(request: contracts.OnePack, context) -> tuple[dict, object]:
    """The chain entry and its document, downloaded when this computer does not have it."""
    root, _, client = online(context, _WHY)
    row = remote.call(client, "get", f"/api/policy-packs/{request.pack_id}",
                      failed=f"Unknown policy pack: {request.pack_id}")
    doc = casobj.read_object(root, row["object_id"])
    if doc is None:
        client.download_object(row["object_id"], casobj.object_path(root, row["object_id"]))
        doc = casobj.read_object(root, row["object_id"])
    return row, doc


def show(request: contracts.OnePack, context) -> dict:
    row, doc = _pack(request, context)
    return {**row, "document": doc}


def log(request: contracts.PackLog, context) -> dict:
    _, cfg, client = online(context, _WHY)
    params = {"project_id": request.project_id or cfg.get("project_id"), "limit": request.limit}
    return {"policy_packs": (remote.look(client, "/api/policy-packs", params=params) or {}).get("policy_packs", [])}


def verify(request: contracts.OnePack, context) -> dict:
    row, doc = _pack(request, context)
    expected = hashlib.sha256(f"{row.get('prev_id') or ''}:{row['object_id']}".encode()).hexdigest()
    sig_ok, sig_reason = (None, "no document to verify")
    if isinstance(doc, dict):
        sig_ok, sig_reason = casobj.verify_object(doc)
    return {"id": request.pack_id, "chain_ok": expected == row.get("chain_hash"), "signature_ok": sig_ok,
            "reason": sig_reason}

"""Capability canaries: a small fixed set of metric checks that must not regress. A suite is an object in the vault;
`.av/canaries.json` maps its name to the object; a result is reported to the registry."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import casobj, remote
from av_engine.callsite import repository
from av_engine.fsutil import atomic_write_json, read_json
from av_engine.handoff import load_commit, resolve_head
from av_engine.repo import current_improver_id, load_config

from .. import contracts, rules

_WHY = "canary results are server-authoritative."


def registry_path(repo_root):
    return repo_root / ".av" / "canaries.json"


def load_registry(repo_root) -> dict:
    return read_json(registry_path(repo_root), {})


def register(request: contracts.RegisterCanary, context) -> dict:
    root, name = repository(context), request.name
    try:
        suite = json.loads(Path(request.file).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AVError("validation", f"{request.file} is not valid JSON: {exc}") from None
    if not isinstance(suite, dict) or not isinstance(suite.get("checks"), list) or not suite["checks"]:
        raise AVError("validation", 'Suite must be {"checks": [{"name","metric","op",'
                                    '"threshold"|"baseline_ref"}, ...]} with at least one check.')
    suite.setdefault("kind", "canary_suite")
    suite.setdefault("name", name)
    object_id = casobj.write_object(root, suite)
    known = load_registry(root)
    known[name] = object_id
    atomic_write_json(registry_path(root), known, sort_keys=True)
    return {"name": name, "object_id": object_id, "checks": len(suite["checks"])}


def listing(request: contracts.Nothing, context) -> dict:
    return {"suites": load_registry(repository(context))}


def run(request: contracts.RunCanary, context) -> dict:
    """Check HEAD's metrics and report the outcome; a failed canary is an answer, not a refusal."""
    root, name = repository(context), request.name
    object_id = load_registry(root).get(name)
    if not object_id:
        raise AVError("validation", f"Unknown canary suite: {name} — `av canary register` first.")
    suite = casobj.read_object(root, object_id)
    if suite is None:
        raise AVError("validation", f"Canary suite object {object_id} is missing locally.")
    _, head_hash = resolve_head(root)
    head = load_commit(root, head_hash) if head_hash else None
    passed, checks = rules.run_checks(suite["checks"], (head or {}).get("metrics") or {})

    improver_id = request.improver_id or current_improver_id(root)
    client = remote.registry(root)
    reported = False
    if improver_id and not getattr(client, "locked", False) and client.server_available():
        if client.upload_object(casobj.object_path(root, object_id), object_id):
            answer = remote.send(client, "post", "/api/canary-results", json={
                "project_id": load_config(root)["project_id"], "improver_id": improver_id,
                "suite_object_id": object_id, "passed": passed, "details": {"checks": checks},
            })
            reported = answer.status_code in (200, 201)
    return {"name": name, "passed": passed, "checks": checks, "reported": reported, "improver_id": improver_id}


def status(request: contracts.CanaryStatus, context) -> dict:
    """The most recent result of an improver version."""
    root = repository(context)
    cfg = load_config(root)
    improver_id = request.improver_id or current_improver_id(root)
    if not improver_id:
        raise AVError("validation", "No improver id given and no current pointer set.")
    client = remote.require_online(root, _WHY)
    params = {"project_id": request.project_id or cfg.get("project_id"), "improver_id": improver_id, "limit": 1}
    rows = (remote.look(client, "/api/canary-results", params=params) or {}).get("canary_results", [])
    return {"latest": rows[0] if rows else None, "improver_id": improver_id}


def latest_canary_passed(repo_root, client, project_id: str, improver_id: str) -> bool:
    """`av improver promote`'s second gate: the most recent result of this version exists and passed."""
    resp = remote.send(client, "get", "/api/canary-results",
                       params={"project_id": project_id, "improver_id": improver_id, "limit": 1})
    if resp.status_code != 200:
        return False
    rows = resp.json().get("canary_results", [])
    return bool(rows) and bool(rows[0].get("passed"))

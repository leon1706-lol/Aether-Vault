"""Self-edit proposals: a diff with its reason and risk, approved or rejected, then applied as the next improver
version. Applying records the transition; running the diff is a sandbox job of its own."""
from __future__ import annotations

import uuid

from av_core.errors import AVError
from av_engine import casobj, remote
from av_engine.callsite import online, repository
from av_engine.freeze import refuse_if_frozen
from av_engine.fsutil import atomic_write_text
from av_engine.repo import current_improver_id

from .. import contracts
from .improver import improver_dir, now, set_current
from .shared import WHY_IMPROVER, upload


def propose(request: contracts.Propose, context) -> dict:
    root = repository(context)
    refuse_if_frozen(root)
    _, cfg, client = online(context, WHY_IMPROVER)
    improver_id = request.improver_id or current_improver_id(root)
    document = {"kind": "change_set", "improver_id": improver_id, "diff": request.diff_text,
                "rationale": request.rationale, "risk": request.risk, "created_at": now()}
    signature = casobj.sign_object(document, root)
    if signature:
        document["signature"] = signature
    object_id = upload(root, client, document, "change-set")
    new_id = str(uuid.uuid4())
    body = remote.call(client, "post", "/api/change-sets", failed="Registry rejected the proposal", json={
        "id": new_id, "project_id": cfg["project_id"], "improver_id": improver_id, "object_id": object_id,
        "risk": request.risk})
    return {"id": body.get("id", new_id), "improver_id": improver_id, "risk": request.risk, "object_id": object_id}


def _transition(client, change_set_id: str, status: str) -> dict:
    return remote.call(client, "post", f"/api/change-sets/{change_set_id}/status", json={"status": status},
                       failed=f"Cannot transition change set {change_set_id} to {status!r}")


def review(request: contracts.ReviewChangeSet, context) -> dict:
    _, _, client = online(context, WHY_IMPROVER)
    return _transition(client, request.change_set_id, request.decision)


def parent_manifest(client, improver_id: str | None) -> str | None:
    if not improver_id:
        return None
    resp = remote.send(client, "get", f"/api/improvers/{improver_id}")
    return resp.json().get("manifest_object_id") if resp.status_code == 200 else None


def empty_manifest(repo_root, client) -> str:
    """A change set without a known parent still needs a manifest to point at: one that lists no files."""
    document = {"kind": "improver_manifest", "manifest_version": "1.0", "parent_id": None, "code": [], "prompts": [],
                "tool_schemas": [], "policy_pack_id": None, "created_at": now()}
    object_id = casobj.write_object(repo_root, document)
    client.upload_object(casobj.object_path(repo_root, object_id), object_id)
    return object_id


def apply(request: contracts.OneChangeSet, context) -> dict:
    root = repository(context)
    refuse_if_frozen(root)
    _, cfg, client = online(context, WHY_IMPROVER)
    change_set_id = request.change_set_id
    change_set = remote.call(client, "get", f"/api/change-sets/{change_set_id}",
                             failed=f"Unknown change set: {change_set_id}")
    if change_set["status"] != "approved":
        raise AVError("validation", f"Change set {change_set_id} is '{change_set['status']}', not 'approved' — run "
                                    f"`av improver review {change_set_id} --approve` first.")
    previous = current_improver_id(root)
    new_id = str(uuid.uuid4())
    answer = remote.call(client, "post", "/api/improvers", failed="Failed to mint the applied improver version", json={
        "id": new_id, "project_id": cfg["project_id"],
        "manifest_object_id": parent_manifest(client, change_set.get("improver_id")) or empty_manifest(root, client),
        "parent_id": change_set.get("improver_id")})
    applied = answer.get("id", new_id)
    _transition(client, change_set_id, "applied")
    if previous:
        improver_dir(root).mkdir(parents=True, exist_ok=True)
        atomic_write_text(improver_dir(root) / "last_good", previous)
    set_current(root, applied)
    return {"change_set_id": change_set_id, "new_improver_id": applied, "previous_improver_id": previous}

"""Improver versions: an agent's own code, prompts and tool schemas, content-addressed and chained to their parent.
`.av/improver/current` names the active one."""
from __future__ import annotations

import datetime
import os
import uuid
from pathlib import Path

from av_engine import casobj, remote
from av_engine.callsite import online, repository
from av_engine.freeze import refuse_if_frozen
from av_engine.fsutil import atomic_write_text
from av_engine.repo import current_improver_id
from av_engine.staging import hash_file_safe

from .. import contracts
from .shared import WHY_IMPROVER, fetch, upload


def improver_dir(repo_root):
    return repo_root / ".av" / "improver"


def set_current(repo_root, improver_id: str) -> None:
    improver_dir(repo_root).mkdir(parents=True, exist_ok=True)
    atomic_write_text(improver_dir(repo_root) / "current", improver_id)


def is_within(path, root) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def hash_paths(repo_root, raw_paths: tuple) -> list[dict]:
    out = []
    for raw in raw_paths:
        path = Path(raw)
        if not path.is_absolute():
            path = repo_root / path
        if not path.is_file():
            continue
        name = str(path.resolve().relative_to(repo_root.resolve())) if is_within(path, repo_root) else str(path)
        out.append({"path": name.replace(os.sep, "/"), "hash": hash_file_safe(str(path))})
    return out


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def register(request: contracts.Register, context) -> dict:
    root = repository(context)
    refuse_if_frozen(root)
    _, cfg, client = online(context, WHY_IMPROVER)
    parent_id = request.parent_id or current_improver_id(root)
    manifest = {
        "kind": "improver_manifest",
        "manifest_version": "1.0",
        "parent_id": parent_id,
        "code": hash_paths(root, tuple(request.code_paths)),
        "prompts": hash_paths(root, tuple(request.prompt_paths)),
        "tool_schemas": hash_paths(root, tuple(request.tool_schema_paths)),
        "policy_pack_id": request.policy_pack_id,
        "created_at": now(),
    }
    if request.sign:
        signature = casobj.sign_object(manifest, root)
        if signature:
            manifest["signature"] = signature
    manifest_id = upload(root, client, manifest, "improver manifest")
    new_id = str(uuid.uuid4())
    body = remote.call(client, "post", "/api/improvers", failed="Registry rejected the improver version", json={
        "id": new_id, "project_id": cfg["project_id"], "manifest_object_id": manifest_id, "parent_id": parent_id})
    improver_id = body.get("id", new_id)
    set_current(root, improver_id)
    return {"id": improver_id, "manifest_object_id": manifest_id, "parent_id": parent_id,
            "code_files": len(manifest["code"]), "prompt_files": len(manifest["prompts"]),
            "tool_schema_files": len(manifest["tool_schemas"]), "signed": "signature" in manifest}


def current(request: contracts.Nothing, context) -> dict:
    return {"id": current_improver_id(repository(context))}


def use(request: contracts.OneImprover, context) -> dict:
    """Moves the local pointer only; it does not ask the registry whether the version exists."""
    set_current(repository(context), request.improver_id)
    return {"id": request.improver_id}


def listing(request: contracts.ListImprovers, context) -> dict:
    root, cfg, client = online(context, WHY_IMPROVER)
    params = {"project_id": request.project_id or cfg.get("project_id"), "limit": request.limit}
    return {"improvers": (remote.look(client, "/api/improvers", params=params) or {}).get("improvers", [])}


def _row(client, improver_id: str, **params) -> dict:
    return remote.call(client, "get", f"/api/improvers/{improver_id}", failed=f"Unknown improver version: {improver_id}",
                       **params)


def show(request: contracts.OneImprover, context) -> dict:
    root, _, client = online(context, WHY_IMPROVER)
    row = _row(client, request.improver_id)
    return {**row, "manifest": fetch(root, client, row["manifest_object_id"])}


def lineage(request: contracts.Lineage, context) -> dict:
    _, _, client = online(context, WHY_IMPROVER)
    return remote.call(client, "get", f"/api/improvers/{request.improver_id}/lineage",
                       params={"depth": request.depth}, failed=f"Unknown improver version: {request.improver_id}")

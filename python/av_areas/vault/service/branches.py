"""Local branches, and moving one on the registry to the trash."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote, worktree
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts


def listing(request: contracts.Nothing, context) -> dict:
    return {"branches": worktree.list_branches(repository(context))}


def create(request: contracts.OneName, context) -> dict:
    try:
        commit_hash = worktree.create_branch(repository(context), request.name)
    except worktree.WorktreeError as exc:
        raise AVError("validation", exc.message) from None
    return {"created": request.name, "at": commit_hash}


def delete(request: contracts.DeleteBranch, context) -> dict:
    try:
        tip = worktree.delete_branch(repository(context), request.name, force=request.force)
    except worktree.WorktreeError as exc:
        raise AVError("validation", exc.message) from None
    return {"deleted": request.name, "was": tip}


def delete_remote(request: contracts.OneName, context) -> dict:
    root = repository(context)
    project_id = load_config(root)["project_id"]
    data = remote.administer(remote.registry(root), "DELETE", f"/api/projects/{project_id}/branches/{request.name}",
                             what="branch", missing=f"No branch '{request.name}' on the registry.")
    return {"deleted": request.name, "trash_id": data["id"], "purge_at": data["purge_at"]}

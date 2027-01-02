"""Moving HEAD and the working tree: a branch or a commit, a new branch, or single paths from a commit."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import worktree
from av_engine.callsite import repository
from av_engine.repo import load_config, resolve_remote

from .. import contracts


def _client(repo_root: Path, context) -> object:
    """The caller's own client when it brings one."""
    given = context.extra.get("client")
    if given:
        return given()
    from av_engine.client import VaultClient  # when called: a program may replace it

    return VaultClient(*resolve_remote(repo_root, load_config(repo_root)))


def _refused(exc: worktree.WorktreeError) -> AVError:
    """`dirty`, when there, is every file the switch would have overwritten."""
    refusal = AVError("validation", exc.message, exc.data)
    refusal.dirty = getattr(exc, "dirty", None)
    return refusal


def _checkout(repo_root: Path, target: str, force: bool, context) -> dict:
    return worktree.checkout(repo_root, _client(repo_root, context), target, force=force)


def checkout(request: contracts.Checkout, context) -> dict:
    try:
        return _checkout(repository(context), request.target, request.force, context)
    except worktree.WorktreeError as exc:
        raise _refused(exc) from None


def switch(request: contracts.Checkout, context) -> dict:
    """Like checkout, but only to a branch."""
    name = request.target
    if not (repository(context) / ".av" / "refs" / "heads" / name).exists():
        raise AVError("validation", f"No branch '{name}'. `av switch -c {name}` creates it; "
                      f"`av checkout {name}` goes to a tag or commit.")
    return checkout(request, context)


def new_branch(request: contracts.NewBranch, context) -> dict:
    """Creates the branch, at `start` if given, and switches to it."""
    repo_root, name = repository(context), request.name
    try:
        if request.start is None:
            commit_hash = worktree.create_branch(repo_root, name)
            worktree.attach(repo_root, name)  # same commit, so local changes simply come along
            return {"target": name, "commit_hash": commit_hash, "branch": name, "created": True}
        return {**worktree.branch_from(repo_root, name, request.start, force=request.force,
                                         checkout_to=lambda *args: _checkout(*args, context)),
                "created": True}
    except worktree.WorktreeError as exc:
        raise _refused(exc) from None


def restore(request: contracts.Restore, context) -> dict:
    repo_root = repository(context)
    try:
        return worktree.restore(repo_root, _client(repo_root, context), request.source, request.paths, force=request.force)
    except worktree.WorktreeError as exc:
        raise AVError("validation", exc.message, exc.data) from None

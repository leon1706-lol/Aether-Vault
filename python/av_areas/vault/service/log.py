"""Local history, newest first. `av log` calls `entries` directly, like `av status` does its service."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from av_core.errors import AVError
from av_engine import history

if TYPE_CHECKING:
    from .. import contracts


def _repository(context) -> Path:
    from av_engine.callsite import repository  # not at the top: it loads the operation types, which `av log` skips

    return repository(context)


def log(request: contracts.Log, context) -> dict:
    return entries(_repository(context), request.limit, request.branch, request.show_all)


def entries(repo_root: Path, limit: int = 30, branch: str | None = None, show_all: bool = False) -> dict:
    """`tree` is left out of each commit (it can be large); `short` matches what `commit` and `checkout` answer."""
    head_hash = None
    if show_all:
        commits = history.collect_all_commits(repo_root, limit)
    else:
        head_hash, err = history.resolve_start_hash(repo_root, branch)
        if err:
            raise AVError("validation", err)
        commits = history.walk_history(repo_root, head_hash, limit) if head_hash is not None else []
    if not commits:
        return {"commits": []}
    decorations = history.collect_branch_decorations(repo_root)
    return {"commits": [
        {**{k: v for k, v in commit.items() if k != "tree"},
         "short": commit["hash"][:7],
         "decorations": decorations.get(commit["hash"], []),
         "is_head": bool(head_hash) and commit["hash"] == head_hash}
        for commit in commits
    ]}

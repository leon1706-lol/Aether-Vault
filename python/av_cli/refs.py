"""Resolves a user-typed ref to a commit dict: `HEAD`, `HEAD~N`, a branch name, or a hash
prefix. Read-only; the commands that write history keep their own resolution."""
from __future__ import annotations

from pathlib import Path


def resolve_commit(repo_root: Path, ref: str) -> dict | None:
    """The commit `ref` names, or None when it names nothing (or a hash prefix is ambiguous)."""
    from .handoff import _commit_parent, load_commit, resolve_head

    base, tilde, count = ref.strip().partition("~")
    try:
        steps = (int(count) if count else 1) if tilde else 0
    except ValueError:
        return None
    if base in ("", "HEAD", "@"):
        _, digest = resolve_head(repo_root)
    else:
        branch = repo_root / ".av" / "refs" / "heads" / base
        digest = branch.read_text(encoding="utf-8").strip() if branch.is_file() else base
    commit = load_commit(repo_root, digest) if digest else None
    for _ in range(steps):
        parent = _commit_parent(commit)
        commit = load_commit(repo_root, parent) if parent else None
        if commit is None:
            return None
    return commit

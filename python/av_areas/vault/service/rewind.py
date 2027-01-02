"""Undoing: revert records the inverse of a commit, reset moves the branch. Both are refused while the project is
frozen, and neither drops history: the old tip stays in the reflog."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.commitpath import commit_staged, tip_run_id
from av_engine.freeze import refuse_if_frozen
from av_engine.index import Index
from av_engine.materialize import _collect_dirty_paths, _materialize_tree

from .. import contracts
from .history_view import commit_of


def revert(request: contracts.Revert, context) -> dict:
    """`context.extra["result_sink"]`, when given as None, lets the commit report itself on the screen."""
    from av_engine import refs
    from av_engine.handoff import load_commit
    from av_engine.merge import three_way_tree_merge

    root = repository(context)
    refuse_if_frozen(root)
    commit_hash, commit = commit_of(root, request.rev)
    head = refs.head_state(root)[1]
    if not head:
        raise AVError("validation", "Nothing to revert onto: the current branch has no commits.")
    parents = refs.commit_parents(commit)
    mainline = request.mainline
    if len(parents) > 1 and mainline is None:
        raise AVError("validation", f"{commit_hash[:7]} is a merge commit: pass --mainline N (1..{len(parents)}).")
    if mainline is not None and mainline > max(len(parents), 1):
        raise AVError("validation", f"--mainline {mainline} is out of range for {commit_hash[:7]}.")
    parent = parents[(mainline or 1) - 1] if parents else None
    parent_tree = (load_commit(root, parent) or {}).get("tree", {}) if parent else {}
    head_tree = (load_commit(root, head) or {}).get("tree", {})
    merged, conflicts = three_way_tree_merge(commit.get("tree", {}), head_tree, parent_tree)
    if conflicts:
        remediation = [f"av diff {commit_hash[:7]} HEAD", "edit the listed paths by hand, then `av add` and `av commit`"]
        raise AVError("merge_conflict", f"Cannot revert {commit_hash[:7]}: {len(conflicts)} path(s) changed since.",
                      {"conflicts": conflicts, "conflict_count": len(conflicts), "commit": commit_hash, "head": head,
                       "commit_run_id": tip_run_id(root, commit_hash), "head_run_id": tip_run_id(root, head),
                       "remediation": remediation})
    if merged == head_tree:
        raise AVError("nothing_to_commit", f"Reverting {commit_hash[:7]} changes nothing.")

    idx = Index(root)
    if _collect_dirty_paths(root, idx, merged):
        raise AVError("validation", "Working tree has uncommitted changes: commit or stash them before reverting.")
    _materialize_tree(root, remote.registry(root), merged, idx)
    idx = Index(root)
    for path in set(merged) | set(head_tree):
        if merged.get(path) != head_tree.get(path):
            if path in merged:
                idx.entries[path]["staged"] = True
            else:
                idx.removed.append(path)
    idx.save()
    if request.no_commit:
        return {"reverted": commit_hash, "commit": None, "queued": False}
    first_line = (commit.get("message") or commit_hash[:7]).splitlines()[0]
    outcome: dict = {}
    new_hash = commit_staged(root, request.message or f'Revert "{first_line}"', idx=idx,
                             result_sink=context.extra.get("result_sink", lambda result: None),
                             outcome_sink=outcome.update)
    return {"reverted": commit_hash, "commit": new_hash, "queued": outcome.get("queued", False)}


def move_branch(repo_root: Path, rev: str, mode: str, yes: bool) -> tuple[str, str | None, str]:
    """`av reset` without its freeze check, which the caller owns: returns (branch, old tip, new tip)."""
    from av_engine import refs

    branch, old = refs.head_state(repo_root)
    if not branch:
        raise AVError("validation", "HEAD is detached: check out a branch before resetting.")
    new_hash, commit = commit_of(repo_root, rev)
    tree = commit.get("tree", {})
    idx = Index(repo_root)
    if mode == "hard" and not yes and _collect_dirty_paths(repo_root, idx, tree):
        raise AVError("validation", "--hard would discard uncommitted changes: re-run with --yes.")
    if mode == "hard":
        _materialize_tree(repo_root, remote.registry(repo_root), tree, idx, verify=True)
        (repo_root / ".av" / "merge_state.json").unlink(missing_ok=True)  # like Git: a hard reset ends a merge
        (repo_root / ".av" / "last_conflict.json").unlink(missing_ok=True)
    elif mode == "mixed":
        _reset_index(idx, tree)
    refs.write_ref(repo_root, f"refs/heads/{branch}", new_hash, f"reset: moving to {rev}")
    return branch, old, new_hash


def _reset_index(idx, tree: dict) -> None:
    """Points the index at `tree` without touching files: paths whose bytes differ read as modified."""
    new_entries = {}
    for path, entry in tree.items():
        kept = idx.entries.get(path)
        row = {k: v for k, v in entry.items()}
        row["staged"] = False
        if kept is not None and kept.get("hash") == entry.get("hash"):
            row.update({"size": kept.get("size", row.get("size")), "mtime_ns": kept.get("mtime_ns", 0)})
        else:
            row.setdefault("size", 0)
            row["mtime_ns"] = 0  # forces the next `av status` to re-hash and report the change
        new_entries[path] = row
    idx.entries = new_entries
    idx.removed = []
    idx.save()


def reset(request: contracts.Reset, context) -> dict:
    root = repository(context)
    refuse_if_frozen(root)
    branch, old, new_hash = move_branch(root, request.rev, request.mode, request.yes)
    return {"branch": branch, "from": old, "to": new_hash, "mode": request.mode}

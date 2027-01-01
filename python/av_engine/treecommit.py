"""Commits made from a tree or a set of paths, and what a commit records about its code and run."""
from __future__ import annotations

import os
from pathlib import Path

from av_engine.index import Index
from av_engine.pathsafe import validate_tree_paths
from .commitpath import BranchMovedError, NothingChangedError, _finalize_commit, commit_staged, resolve_run_id
from .exceptions import ValidationError
from .fsutil import RepoLock
from .ignore import iter_working_files
from .materialize import _collect_dirty_paths, _materialize_tree
from .repo import commit_author, load_config, resolve_remote
from .staging import _compute_stage_result, stage_one_file


class _MemoryIndex(Index):
    """An index that lives only in memory: `_finalize_commit` clears its staged flags and saves it, which must not touch the
    user's real index when the commit does not come from their working tree."""

    def __init__(self, repo_root: Path, entries: dict) -> None:
        self.repo_root, self.index_path, self.entries, self.removed = repo_root, repo_root / ".av" / "index", entries, []

    def save(self) -> None:
        return None


def commit_tree_changes(
    repo_root: Path,
    *,
    base: str | None,
    branch: str,
    changes: dict,
    message: str,
    run_id: str | None = None,
    push: bool = False,
    result_sink=None,
    tags: tuple = (),
) -> str:
    """Commit `changes` on top of the commit `base` onto `branch`: THE seam for writers that do not own a working tree (the
    Driver's overlay). `changes` maps a repository path to the file holding its new content, or None to delete it. Still the single
    commit writer: staging is `_compute_stage_result`, the commit is `_finalize_commit`; the user's index is never read or written.
    Raises BranchMovedError when `branch` no longer points at `base` (a new branch is always allowed) and no ref is moved.
    A branch that already holds exactly these changes on top of `base` is returned as it is: a caller stopped after its commit
    may ask again."""
    from av_engine import sync as _sync
    from av_engine import refs as _refs

    try:
        _refs.validate_ref_name(branch)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    if "/" in branch:  # the same rule as `av branch`: a slashed name breaks everything that lists branches
        raise ValidationError(f"invalid branch name '{branch}': branches are flat (no '/')")
    lock = RepoLock(repo_root).acquire()
    try:
        from av_engine import mergeflow

        if mergeflow.in_progress(repo_root):
            raise mergeflow.MergeFlowError("A merge is in progress: `av merge --continue` or `av merge --abort` first.")
        cfg = load_config(repo_root)
        ref_path = repo_root / ".av" / "refs" / "heads" / branch
        tip = ref_path.read_text(encoding="utf-8").strip() if ref_path.is_file() else ""
        moved = bool(tip and tip != (base or ""))
        refusal = f"branch '{branch}' moved since the mount saw it; commit to another branch with --branch NAME"
        there = (_sync.load_local_commit(repo_root, tip) or {}) if moved else {}
        if moved and there.get("parents") != ([base] if base else []):
            raise BranchMovedError(refusal)
        head = (repo_root / ".av" / "HEAD").read_text(encoding="utf-8").strip() if (repo_root / ".av" / "HEAD").exists() else ""
        checked_out = head == f"ref: refs/heads/{branch}"
        work_idx = Index(repo_root) if checked_out else None
        if work_idx is not None and (work_idx.removed or _collect_dirty_paths(repo_root, work_idx)):
            raise BranchMovedError(f"branch '{branch}' is checked out here and has uncommitted changes; commit or stash them, "
                                   "or commit to another branch with --branch NAME")
        base_commit = _sync.load_local_commit(repo_root, base) if base else None
        if base and base_commit is None:
            raise ValidationError(f"the base commit {base[:12]} is not in this repository")
        tree: dict = {path: dict(entry) for path, entry in ((base_commit or {}).get("tree") or {}).items()}
        threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
        from av_engine.attributes import flags_for, load_attributes

        rules, idx = load_attributes(repo_root), _MemoryIndex(repo_root, {})
        changed: set[str] = set()
        for rel, source in changes.items():
            validate_tree_paths([rel])
            if source is None:
                tree.pop(rel, None)
                continue
            if isinstance(source, dict) and "__entry__" in source:  # an entry of another local commit, replayed as it was
                tree[rel] = dict(source["__entry__"])
                changed.add(rel)
                continue
            if isinstance(source, dict):  # a file of the base kept under a new name: its tree entry as it was
                kept = ((base_commit or {}).get("tree") or {}).get(source["__base_entry__"])
                if kept is None:
                    raise ValidationError(f"{source['__base_entry__']} is not in the base commit")
                tree[rel] = dict(kept)
                continue
            result = _compute_stage_result(repo_root, threshold_bytes, Path(source), rel, idx.classify_file(rel), None,
                                           flags_for(rules, rel), write_pointer=False)
            if result is None:
                raise ValidationError(f"{rel} is a pointer file, not content")
            tree[rel] = {"hash": result["hash"], "size": result["size"], "type": result["file_type"],
                         "layers": result["layers"], "chunks": result["chunks"], **({"blocks": result["blocks"]} if result.get("blocks") else {})}
            changed.add(rel)
        if tree == ((base_commit or {}).get("tree") or {}):
            raise NothingChangedError("the changes leave the tree as it was")
        if moved:
            if there.get("tree") != tree:
                raise BranchMovedError(refusal)
            return tip
        import datetime as _dt

        commit_data: dict = {
            "parents": [base] if base else [], "author": commit_author(cfg), "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "message": message, "tree": tree, "tags": list(tags), "metrics": {},
            "project_id": cfg["project_id"], "project_name": cfg["project_name"],
        }
        run_id = resolve_run_id(repo_root, run_id)
        if run_id:
            commit_data["run_id"] = run_id
            commit_data["tags"] = commit_data["tags"] + [f"run:{run_id}"]
        idx.entries = {rel: {**entry, "staged": False} for rel, entry in tree.items()}
        from av_engine.client import VaultClient

        client = VaultClient(*resolve_remote(repo_root, cfg))
        if work_idx is not None:  # an untracked file in the way is found before anything is written
            blocked = _collect_dirty_paths(repo_root, work_idx, tree)
            if blocked:
                raise BranchMovedError(f"untracked files are in the way ({', '.join(sorted(blocked)[:5])}); commit to "
                                       "another branch with --branch NAME")
        commit_hash = _finalize_commit(
            repo_root, cfg, client, commit_data=commit_data, tree=tree, ref_path=ref_path, head_path=repo_root / ".av" / "HEAD",
            idx=idx, tags=tuple(commit_data["tags"]), result_sink=result_sink if result_sink is not None else (lambda _r: None),
            defer_upload=not push, changed_paths=changed or None, on_persisted=None if work_idx is not None else lock.release,
        )
        if work_idx is not None:  # still under the lock: the working folder follows the branch it has checked out
            _materialize_tree(repo_root, client, tree, work_idx)
        return commit_hash
    finally:
        lock.release()


def commit_scoped_paths(
    repo_root: Path,
    paths: list[str],
    message: str,
    tags: tuple = (),
    metrics: dict | None = None,
    run_id: str | None = None,
    result_sink=None,
) -> str | None:
    """Stages exactly `paths` and commits ONLY them, leaving unrelated staged work alone.
    THE shared machine-driven-commit seam: framework plugins call this instead of
    chdir-ing and invoking the CLI. Both this and plain `av commit` funnel into
    `_finalize_commit`, so there is still exactly one commit writer.

    Staging runs against the untouched index (so an unchanged re-import stays a no-op),
    then the index is scoped to exactly what THIS staging touched before committing, and
    everything else merges back in `finally` with its staged flag untouched. Missing
    paths are skipped silently (some frameworks announce checkpoints before writing them);
    directories stage recursively via the same rules `av add .` uses.

    Returns the new commit hash, or None when nothing changed.
    """
    from av_engine.attributes import flags_for, load_attributes

    idx = Index(repo_root)
    # Shallow snapshot, not a deepcopy (V1.6.3): `Index.add_entry` always binds a NEW dict
    # for a re-staged path and `clear_staged()` below only ever runs on the scoped index
    # (those new dicts), so the pre-existing entry objects referenced here are never
    # mutated -- a second full copy of every layers/chunks list bought nothing.
    saved = dict(idx.entries)
    baseline_keys = set(saved)
    # Staged-before-this-call set: lets the scoping step tell "this staging staged it"
    # apart from "the user had this staged long before" — both read staged=True after.
    pre_staged = {rel for rel, entry in saved.items() if entry.get("staged")}

    cfg = load_config(repo_root)
    threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
    rules = load_attributes(repo_root)

    # resolve_run_id() is THE one precedence rule (explicit > env > state), shared with
    # av commit/av watch -- see its docstring.
    run_id = resolve_run_id(repo_root, run_id)

    try:
        for raw_path in paths:
            p = Path(raw_path)
            if not p.is_absolute():
                p = repo_root / p
            p = p.resolve()
            targets = list(iter_working_files(p, repo_root=repo_root)) if p.is_dir() else [p]
            for fpath in targets:
                if not fpath.exists():
                    continue
                rel = str(fpath.relative_to(repo_root)).replace(os.sep, "/")
                if rel.endswith(".av-pointer"):
                    continue
                stage_one_file(repo_root, idx, threshold_bytes, fpath, rel,
                               flags_for(rules, rel))

        # Scope to exactly what THIS staging touched: brand-new keys, keys whose content
        # changed under a known path (re-staged), and keys that transitioned into staged
        # because of it. Unchanged re-imports touch nothing → scoped index stays empty →
        # commit_staged returns None (the documented no-op).
        #
        # V1.5.0: no idx.save() here (unlike before) -- the scoped dict stays in memory and
        # is handed straight to commit_staged(idx=idx) below, which writes it exactly once
        # via _finalize_commit's idx.clear_staged(). Writing it here just to have
        # commit_staged immediately re-read + overwrite it was a fully redundant read+write
        # cycle: 3 index reads + 3 writes + a deepcopy per call, down to 1 read + up to 2
        # writes (clear_staged's, and the merge-back below only if this staging actually
        # committed something).
        idx.entries = {
            rel_path: entry
            for rel_path, entry in idx.entries.items()
            if rel_path not in baseline_keys
            or entry.get("hash") != saved[rel_path].get("hash")
            or (entry.get("staged") and rel_path not in pre_staged)
        }

        return commit_staged(
            repo_root, message, tags=tuple(tags), metrics=dict(metrics or {}),
            run_id=run_id, idx=idx, result_sink=result_sink,
        )
    finally:
        # Post-commit index: the scoped targets present (idx already reflects their
        # post-commit state -- clear_staged() ran on this exact object) merged with
        # everything the user had staged/tracked before, untouched. Reuses `idx` in memory
        # instead of a fresh Index(repo_root) reload -- it's already exactly the right
        # object, whether commit_staged committed something or returned None early.
        for rel_path, entry in saved.items():
            if rel_path not in idx.entries:
                idx.entries[rel_path] = entry
        idx.save()

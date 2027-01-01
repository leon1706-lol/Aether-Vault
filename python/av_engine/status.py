"""What changed in the working copy."""
from __future__ import annotations

import os
from pathlib import Path

from av_engine.index import Index
from .ignore import _walk_working, iter_working_files, visible_working_file
from .staging import _Touched, compare_meta_safe


def compute_status(repo_root: Path, idx: Index) -> tuple[list[str], list[str], list[str], list[str]]:
    """Returns (staged, modified, deleted, untracked) rel_paths — the same dirty-state
    classification `status()` displays, factored out so `av stash` can compute exactly the same
    dirty set instead of re-deriving its own (slightly different) notion of "dirty".

    Inside the daemon with `AV_FSMONITOR=1` a verified change monitor may narrow the scan
    (`fswatch.narrowed_status`); anything it cannot vouch for runs the full scan below."""
    from av_engine import fswatch

    if fswatch.enabled():
        narrowed = fswatch.narrowed_status(
            repo_root, idx, lambda collect: _status_full(repo_root, idx, collect),
            visible_working_file(repo_root), lambda d: iter_working_files(d, repo_root=repo_root), compare_meta_safe)
        if narrowed is not None:
            return narrowed
    return _status_full(repo_root, idx, False)


def _status_full(repo_root: Path, idx: Index, collect: bool):
    """The complete scan. With `collect`, also returns the disk listing and per-file stat verdicts the monitor
    keeps as its baseline."""
    staged, modified, deleted, untracked = [], [], [], []
    stat_ok: dict = {}

    disk_files: set[str] = set()
    for _, folder, name in _walk_working(repo_root, repo_root):
        disk_files.add(folder + name)
    prefix = os.path.join(str(repo_root), "")

    touched = _Touched(repo_root)
    for rel_path, entry in idx.entries.items():
        # The walk prunes ignored directories, so absence from it doesn't mean absence from
        # disk: a file added explicitly from under one (`av add ml/versions/x`) is still there.
        if rel_path not in disk_files and not (repo_root / rel_path).exists():
            deleted.append(rel_path)
        else:
            if entry.get("staged"):
                staged.append(rel_path)  # and also modified when edited since `add`
            key = (entry["size"], entry["mtime_ns"])
            verdict = compare_meta_safe(prefix + rel_path, *key)
            if collect:
                stat_ok[rel_path] = (key, verdict)
            if not verdict and not touched.same(rel_path, entry):
                modified.append(rel_path)
    touched.save()

    for rel_path in disk_files:
        if rel_path not in idx.entries:
            untracked.append(rel_path)

    result = staged, modified, deleted, untracked
    return (result, disk_files, stat_ok) if collect else result

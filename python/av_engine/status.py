"""What changed in the working copy."""
from __future__ import annotations

import os
from pathlib import Path

from av_engine.index import Index
from .ignore import _walk_working, iter_working_files, visible_working_file
from .staging import _Touched, compare_meta_safe, get_file_meta_safe, meta_matches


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


#: From this many files on, sizes and times are read in parts side by side. More than four parts are slower again.
_PARALLEL_STATS_FROM = 5_000
_STAT_THREADS = 4


def _file_metas(repo_root: Path, paths: list[str]) -> list[dict]:
    """`get_file_meta_safe` of every path, in the same order."""
    threads = 1
    if len(paths) >= _PARALLEL_STATS_FROM:
        from .threads import python_pool_size, resolve_threads

        threads = min(_STAT_THREADS, python_pool_size(resolve_threads(repo_root)))
    if threads < 2:
        return [get_file_meta_safe(path) for path in paths]
    from concurrent.futures import ThreadPoolExecutor

    size = -(-len(paths) // threads)
    with ThreadPoolExecutor(threads) as pool:
        parts = pool.map(lambda at: [get_file_meta_safe(p) for p in paths[at:at + size]], range(0, len(paths), size))
        return [meta for part in parts for meta in part]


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
    present = []
    for rel_path, entry in idx.entries.items():
        # The walk prunes ignored directories, so absence from it doesn't mean absence from
        # disk: a file added explicitly from under one (`av add ml/versions/x`) is still there.
        if rel_path not in disk_files and not (repo_root / rel_path).exists():
            deleted.append(rel_path)
        else:
            present.append((rel_path, entry))
    metas = _file_metas(repo_root, [prefix + rel_path for rel_path, _ in present])
    for (rel_path, entry), meta in zip(present, metas):
        if entry.get("staged"):
            staged.append(rel_path)  # and also modified when edited since `add`
        key = (entry["size"], entry["mtime_ns"])
        verdict = meta_matches(prefix + rel_path, meta, *key)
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

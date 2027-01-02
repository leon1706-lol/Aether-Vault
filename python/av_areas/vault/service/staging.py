"""The index: staging files, dropping them from tracking, taking them back and saying what differs.

`av add` and `av status` call `add_files` and `status_of` directly, without the operation machinery and its request
classes, which would cost them a sixth of their time."""
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from av_core.errors import AVError
from av_engine import worktree
from av_engine.fsutil import RepoLock
from av_engine.ignore import iter_working_files
from av_engine.index import Index
from av_engine.pending import load_pending_push
from av_engine.repo import load_config
from av_engine.staging import _compute_stage_result, apply_stage_result, compare_meta_safe
from av_engine.status import compute_status
from av_engine.threads import configure_native_threads, effective_stage_workers, release_native_pool

if TYPE_CHECKING:
    from .. import contracts


def _repository(context) -> Path:
    from av_engine.callsite import repository  # not at the top: it loads the operation types, which add and status skip

    return repository(context)


def _ordered_map(fn, items: list, workers: int):
    """`fn(item)` on `workers` threads, yielded in input order as each is ready; the first failing item (in
    that order) raises. `concurrent.futures` would cost every cold `add` its import of `logging`."""
    import threading

    done: dict = {}
    ready = threading.Condition()
    todo = iter(enumerate(items))

    def work():
        while True:
            with ready:
                number, item = next(todo, (None, None))
            if number is None:
                return
            try:
                outcome = (fn(item), None)
            except BaseException as exc:  # handed to the caller's thread
                outcome = (None, exc)
            with ready:
                done[number] = outcome
                ready.notify_all()

    threads = [threading.Thread(target=work) for _ in range(min(workers, len(items)))]
    for thread in threads:
        thread.start()
    try:
        for number in range(len(items)):
            with ready:
                ready.wait_for(lambda number=number: number in done)
                value, error = done.pop(number)
            if error is not None:
                raise error
            yield value
    finally:
        for thread in threads:
            thread.join()


def _chosen_files(repo_root: Path, paths: tuple) -> list[Path]:
    found: list[Path] = []
    resolved_root = repo_root.resolve()
    for p in paths:
        path_obj = Path(p).resolve()
        if not path_obj.is_relative_to(resolved_root):
            raise AVError("validation", f"Path '{p}' is outside the repository.", {"reason": "path_outside_repo"})
        if path_obj.is_file() and not path_obj.name.endswith(".av-pointer"):  # a stub, not content
            found.append(path_obj)
        elif path_obj.is_dir():
            found.extend(iter_working_files(path_obj, repo_root=repo_root))
    return found


def add(request: contracts.Add, context) -> dict:
    return add_files(_repository(context), request.paths, request.threads)


def add_files(repo_root: Path, paths: tuple, threads: int | None = None) -> dict:
    idx = Index(repo_root)
    cfg = load_config(repo_root)
    threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
    files_to_process = _chosen_files(repo_root, paths)

    from av_engine import attributes

    attr_rules = attributes.load_attributes(repo_root)

    # Phase A below is a pure os.stat() comparison against the index: a stat-unchanged file
    # never opens anything (a stub can't replace content without touching mtime, the trust
    # model compare_meta_safe uses everywhere). The pointer-stub check for the files that
    # remain runs on the staging workers, inside _compute_stage_result. (rel_path, fpath, file_type, existing_entry,
    # attr_flags) for every path that's new or genuinely changed, in the exact
    # deterministic order files_to_process already has (user's arg order, sorted within
    # each expanded directory -- see iter_working_files), so applying results in this same
    # order later is independent of how many threads computed them or which finished first.
    work: list[tuple[str, Path, str, dict | None, set]] = []
    for fpath in files_to_process:
        rel_path = str(fpath.relative_to(repo_root)).replace("\\", "/")
        existing_entry = idx.get_entry(rel_path)
        if existing_entry and compare_meta_safe(
            str(fpath), existing_entry["size"], existing_entry["mtime_ns"]
        ):
            continue
        work.append((
            rel_path, fpath, idx.classify_file(rel_path), existing_entry,
            attributes.flags_for(attr_rules, rel_path),
        ))

    if not work:
        # Nothing to hash/split/chunk at all -- skip configure_native_threads() too, so a
        # genuine no-op `av add` never pays for loading the aether_core extension either.
        return {"staged": [], "count": 0}

    resolved_threads = configure_native_threads(repo_root, threads)
    # V1.6.3: the pool is also capped by free RAM / AV_STAGE_WORKERS_MAX -- each worker
    # can hold a layer buffer of AV_STAGE_BUFFER_MB, see development/MEMORY.md.
    pool_size = effective_stage_workers(resolved_threads)

    any_changed = False
    json_staged: list[dict] = []

    def _apply(result: dict | None) -> None:
        nonlocal any_changed
        if result is None:
            return
        any_changed = True
        apply_stage_result(idx, result)
        json_staged.append({
            "path": result["rel_path"],
            "type": result["file_type"],
            "hash": result["hash"],
            "size": result["size"],
        })

    if resolved_threads == 1 or len(work) < 2 or pool_size <= 1:
        # AV_THREADS=1 (or a single/no file) takes the literal old sequential path -- not
        # just "a pool of one" -- so a threading-suspected bug can be isolated by comparing
        # against this exact code path.
        for rel_path, fpath, file_type, existing, flags in work:
            _apply(_compute_stage_result(repo_root, threshold_bytes, fpath, rel_path, file_type, existing, flags))
    else:
        # _ordered_map returns results in INPUT order regardless of completion
        # order -- exactly what makes the apply loop deterministic across thread counts
        # and runs. Workers only do _compute_stage_result's pure per-file work
        # (hash/split/chunk/CAS-write); nothing here touches `idx` or prints except the
        # serial `_apply` on this thread.
        for result in _ordered_map(
            lambda item: _compute_stage_result(
                repo_root, threshold_bytes, item[1], item[0], item[2], item[3], item[4]
            ),
            work, pool_size,
        ):
            _apply(result)
        if os.environ.get("AV_DAEMON_SERVING") == "1":
            # Under the daemon the process outlives this command: don't leave the C++
            # pool's idle worker threads (and their stacks) around until the idle trim.
            release_native_pool()

    if any_changed:
        # Hashing can take long, so it runs unlocked; only these paths' entries are merged into
        # the index as it is now, or a concurrent writer's work would be overwritten.
        with RepoLock(repo_root):
            current = Index(repo_root)
            for item in json_staged:
                current.add_entry(item["path"], item["hash"], item["size"], 0, item["type"], auto_save=False)
                current.entries[item["path"]] = idx.entries[item["path"]]
            current.save()

    return {"staged": json_staged, "count": len(json_staged)}


def remove(request: contracts.Remove, context) -> dict:
    try:
        selected = worktree.remove_tracked(_repository(context), request.paths, cached=request.cached, force=request.force)
    except worktree.WorktreeError as exc:
        raise AVError("validation", exc.message, exc.data) from None
    return {"removed": selected, "count": len(selected), "cached": request.cached}


def unstage(request: contracts.Unstage, context) -> dict:
    """The index only: each staged entry returns to its last committed state, no file is touched."""
    rel_paths, reason = worktree.unstage(_repository(context), request.paths)
    return {"unstaged": [], "reason": reason} if reason else {"unstaged": rel_paths}


def status(request: contracts.Nothing, context) -> dict:
    return status_of(_repository(context))


def status_of(repo_root: Path) -> dict:
    idx = Index(repo_root)

    head_path = repo_root / ".av" / "HEAD"
    branch = "detached"
    if head_path.exists():
        head_content = head_path.read_text().strip()
        if head_content.startswith("ref: refs/heads/"):
            branch = head_content.split("/")[-1]

    staged, modified, deleted, untracked = compute_status(repo_root, idx)

    merging = None
    if (repo_root / ".av" / "last_conflict.json").exists() or (repo_root / ".av" / "merge_state.json").exists():
        from av_engine import mergeflow

        merging = mergeflow.in_progress(repo_root)
    return {
        "branch": branch,
        "staged": sorted(staged),
        "modified": sorted(modified),
        "deleted": sorted(deleted),
        "untracked": sorted(untracked),
        "removed": sorted(idx.removed),
        "queued": len(load_pending_push(repo_root)),
        **({"merging": merging} if merging else {}),
    }

"""Watching a repository and committing what appears, through the one commit path (upload deferred). Polling by default;
with the `watchdog` extra, changes are noticed from filesystem events instead. The decision when to commit is the same."""
from __future__ import annotations

import fnmatch
import os
import threading
import time
from pathlib import Path

from av_engine import attributes as attr_mod
from av_engine.callsite import repository
from av_engine.commitpath import commit_staged, resolve_run_id
from av_engine.index import Index
from av_engine.repo import load_config
from av_engine.staging import hash_file_safe, stage_one_file

from .. import contracts


def _try_start_watchdog(repo_root, pattern: str):
    """Returns (observer, drain_fn) when the watchdog extra is installed, else None.
    `drain_fn()` returns (and clears) the set of rel_paths touched since the last call --
    a superset is fine (a cheap no-op re-stat), a false negative is not, so events are
    filtered only by the --glob pattern, never by event type."""
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except ImportError:
        return None

    touched: set[str] = set()
    lock = threading.Lock()

    def _rel(path: str) -> str | None:
        try:
            rel = os.path.relpath(path, repo_root).replace(os.sep, "/")
        except ValueError:
            return None
        if ".av" in rel.split("/"):
            return None
        return rel if fnmatch.fnmatch(rel, pattern) else None

    class _Handler(FileSystemEventHandler):
        def on_any_event(self, event) -> None:
            for raw in (getattr(event, "src_path", None), getattr(event, "dest_path", None)):
                if not raw:
                    continue
                rel = _rel(raw)
                if rel:
                    with lock:
                        touched.add(rel)

    observer = Observer()
    observer.schedule(_Handler(), str(repo_root), recursive=True)
    observer.start()

    def _drain() -> set[str]:
        with lock:
            paths = set(touched)
            touched.clear()
        return paths

    return observer, _drain


def _scan(repo_root: Path, pattern: str) -> dict[str, tuple[int, int]]:
    """Every matching file outside `.av`, with what tells whether it changed."""
    found = {}
    for dirpath, _dirnames, filenames in os.walk(repo_root):
        if ".av" in dirpath.split(os.sep):
            continue
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, repo_root).replace(os.sep, "/")
            if not fnmatch.fnmatch(rel, pattern):
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            found[rel] = (st.st_mtime_ns, st.st_size)
    return found


def _again(repo_root: Path, seen: dict, candidates: set[str]) -> dict[str, tuple[int, int]]:
    """`seen` with only the touched paths looked at again."""
    current = dict(seen)
    for rel in candidates:
        try:
            st = os.stat(repo_root / rel)
        except OSError:
            current.pop(rel, None)
            continue
        current[rel] = (st.st_mtime_ns, st.st_size)
    return current


def _commit_file(repo_root: Path, rel: str, silent: bool, report) -> dict | None:
    """Stages and commits `rel` when its content is new; None when there is nothing to do."""
    fpath = repo_root / rel
    # One index load and one content hash per file. The skip check compares the index against the FILE's current hash:
    # comparing the index entry with itself meant a modified, tracked checkpoint was never committed again.
    file_hash = hash_file_safe(str(fpath))
    if not file_hash:
        return None
    idx = Index(repo_root)
    entry = idx.get_entry(rel)
    if entry and entry.get("hash") == file_hash and not entry.get("staged"):
        return None
    report("new", {"path": rel})
    # The real staging path (pointers, chunks, attributes), then the one commit path.
    threshold = load_config(repo_root).get("lfs_threshold_mb", 50) * 1024 * 1024
    stage_one_file(repo_root, idx, threshold, fpath, rel, attr_mod.flags_for(attr_mod.load_attributes(repo_root), rel))
    idx.save()
    outcome: dict = {}
    commit_hash = commit_staged(repo_root, f"watch: {rel} @ {time.strftime('%H:%M:%S')}",
                                run_id=resolve_run_id(repo_root), defer_upload=True,
                                result_sink=outcome.update if silent else None, outcome_sink=outcome.update, idx=idx)
    return {"path": rel, "commit_hash": commit_hash, **outcome}


def watch(request: contracts.Watch, context) -> dict:
    """Runs until `max_commits` or an interrupt; `context.extra["report"](event, data)` hears what happens."""
    repo_root = repository(context)
    report = context.extra.get("report", lambda event, data: None)
    watchdog_handle = _try_start_watchdog(repo_root, request.pattern)
    report("started", {"watchdog": watchdog_handle is not None})

    seen: dict[str, tuple[int, int]] = {}   # rel_path -> (mtime_ns, size)
    pending_since: dict[str, float] = {}
    commits_made = 0
    first_tick = True
    reason = "max_commits_reached"
    try:
        while True:
            now = time.monotonic()
            if watchdog_handle is not None and not first_tick:
                # Only paths an event touched, or already waiting to settle, are looked at again.
                current = _again(repo_root, seen, watchdog_handle[1]() | set(pending_since))
            else:
                # A watcher only sees changes from when it starts, so the first pass always looks at everything.
                if watchdog_handle is not None:
                    watchdog_handle[1]()  # drain events queued during the scan below
                current = _scan(repo_root, request.pattern)
                first_tick = False

            for rel, sig in sorted(current.items()):
                if seen.get(rel) != sig:
                    pending_since[rel] = now          # (re)arm debounce timer
                elif rel in pending_since and now - pending_since[rel] >= request.debounce:
                    made = _commit_file(repo_root, rel, request.silent_commits, report)
                    pending_since.pop(rel, None)
                    if made:
                        commits_made += 1
                        report("auto_commit", made)

            seen = current
            if request.max_commits and commits_made >= request.max_commits:
                break
            time.sleep(request.interval)
    except KeyboardInterrupt:
        reason = "keyboard_interrupt"
    finally:
        if watchdog_handle is not None:
            observer = watchdog_handle[0]
            observer.stop()
            observer.join(timeout=5)
    return {"reason": reason, "commits_made": commits_made}

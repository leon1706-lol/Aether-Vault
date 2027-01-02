"""Optional filesystem monitor for the daemon (`AV_FSMONITOR=1`). It only ever NARROWS the work `status` does: the
previous full scan is kept, change events patch it, and only paths that changed are re-examined. Any doubt (no
`watchdog`, an observer error, a missed cookie, a changed index entry, no baseline yet) falls back to the full scan,
so the answer is always the one a full scan would give."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

COOKIE = "fsmonitor-cookie"
COOKIE_TIMEOUT = 2.0


def enabled() -> bool:
    return os.environ.get("AV_FSMONITOR") == "1" and os.environ.get("AV_DAEMON_SERVING") == "1"


class Monitor:
    """Watches one repo root and records the relative paths that changed since the last `drain()`."""

    def __init__(self, repo_root: Path):
        self.root = repo_root
        self.dirty: set[str] = set()
        self.valid = False
        self.baseline: dict | None = None
        self._lock = threading.Lock()
        self._cookie_seen = threading.Event()
        self._cookie_name, self._cookies = f"{COOKIE}-{os.getpid()}-0", 0
        self._observer = None

    def start(self) -> bool:
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            return False
        monitor = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                monitor.record(getattr(event, "src_path", ""), getattr(event, "dest_path", ""))

        try:
            self._observer = Observer()
            self._observer.schedule(Handler(), str(self.root), recursive=True)
            self._observer.start()
        except Exception:
            self._observer = None
            return False
        self.valid = True
        return True

    def stop(self) -> None:
        observer, self._observer = self._observer, None
        self.valid = False
        if observer is not None:
            observer.stop()
            observer.join(timeout=2)

    def _rel(self, path: str) -> str | None:
        if not path:
            return None
        try:
            return Path(path).resolve().relative_to(self.root.resolve()).as_posix()
        except (ValueError, OSError):
            return None

    def record(self, *paths: str) -> None:
        for raw in paths:
            rel = self._rel(raw)
            if rel is None or rel == ".":
                continue
            if rel == f".av/{self._cookie_name}":
                self._cookie_seen.set()
            elif rel == ".av" or rel.startswith(".av/"):
                continue
            else:
                with self._lock:
                    self.dirty.add(rel)

    def sync(self) -> bool:
        """True once every event raised before this call has been delivered: write a cookie file and wait to see its
        own event. A watcher that stalls, dies or overflows fails this and the caller does a full scan."""
        if not self.valid:
            return False
        # a new name each time: a late event of the last cookie (its removal) must not end this wait
        self._cookies += 1
        self._cookie_name = f"{COOKIE}-{os.getpid()}-{self._cookies}"
        cookie = self.root / ".av" / self._cookie_name
        self._cookie_seen.clear()
        try:
            cookie.write_bytes(str(time.time_ns()).encode())
        except OSError:
            self.valid = False
            return False
        seen = self._cookie_seen.wait(COOKIE_TIMEOUT)
        try:
            cookie.unlink()
        except OSError:  # pragma: no cover - the cookie was just written by this process
            pass
        if not seen:
            self.valid = False
        return seen

    def drain(self) -> set[str]:
        with self._lock:
            taken, self.dirty = self.dirty, set()
        return taken


_monitors: dict[str, Monitor] = {}


def monitor_for(repo_root: Path) -> Monitor:
    key = str(repo_root.resolve())
    found = _monitors.get(key)
    if found is None:
        found = _monitors[key] = Monitor(repo_root)
        found.start()
    return found


def reset() -> None:
    for found in _monitors.values():
        found.stop()
    _monitors.clear()


def narrowed_status(repo_root: Path, idx, full, visible, walk, compare):
    """The `compute_status` result, patched from the last scan when the monitor can vouch for it, else None.
    `full(collect)` runs the complete scan; `visible(rel)` says whether the walk would list that file; `walk(dir)`
    lists a directory's files; `compare(path, size, mtime_ns)` is the stat check."""
    mon = monitor_for(repo_root)
    if not mon.valid:
        return None
    synced = mon.sync()
    base = mon.baseline
    if not synced or base is None:
        mon.drain()
        dirs = _dir_mtimes(repo_root, visible)
        result, disk, stat_ok = full(True)
        mon.baseline = {"disk": disk, "stat": stat_ok, "dirs": dirs}
        return result
    dirty = mon.drain()
    disk: set[str] = base["disk"]
    for rel in sorted(_changed_dirs(repo_root, base["dirs"])):
        _relist(repo_root, rel, disk, base["dirs"], visible, walk)
    for rel in sorted(dirty):
        full_path = repo_root / rel
        prefix = rel + "/"
        stale = [p for p in disk if p == rel or p.startswith(prefix)]
        disk.difference_update(stale)
        if full_path.is_dir():
            if visible(rel, True):
                disk.update(p.relative_to(repo_root).as_posix() for p in walk(full_path))
        elif full_path.exists() and visible(rel):
            disk.add(rel)
    base["dirs"] = _dir_mtimes(repo_root, visible)
    return _status_from(repo_root, idx, disk, base["stat"], dirty, compare)


def _dir_mtimes(repo_root: Path, visible) -> dict[str, int]:
    """mtime of every visible directory (the root as ""). A directory's mtime moves whenever an entry is added,
    removed or renamed in it, which holds on NTFS and POSIX alike and does not depend on events being delivered."""
    found: dict[str, int] = {}
    for dirpath, dirnames, _files in os.walk(repo_root):
        here = Path(dirpath)
        rel = here.relative_to(repo_root).as_posix()
        try:
            found["" if rel == "." else rel] = here.stat().st_mtime_ns
        except OSError:
            continue
        dirnames[:] = [d for d in dirnames if visible(f"{rel}/{d}" if rel != "." else d, True)]
    return found


def _drop_tree(disk: set[str], rel: str) -> None:
    prefix = rel + "/" if rel else ""
    disk.difference_update([p for p in disk if p == rel or (prefix and p.startswith(prefix)) or not rel])


def _relist(repo_root: Path, rel: str, disk: set[str], known: dict[str, int], visible, walk) -> None:
    """Re-reads one directory whose entry list changed: its own files, newly appeared subdirectories (walked whole)
    and subdirectories that vanished (dropped whole). Subdirectories it already knew are left to their own mtime."""
    here = repo_root / rel if rel else repo_root
    try:
        entries = list(os.scandir(here))
    except OSError:
        if rel:
            _drop_tree(disk, rel)
        return
    join = (lambda n: f"{rel}/{n}") if rel else (lambda n: n)
    disk.difference_update([p for p in disk if p.rpartition("/")[0] == rel])
    present_dirs = set()
    for entry in entries:
        child = join(entry.name)
        if entry.is_dir(follow_symlinks=False):
            present_dirs.add(child)
            if visible(child, True) and child not in known:
                disk.update(p.relative_to(repo_root).as_posix() for p in walk(repo_root / child))
        elif visible(child):
            disk.add(child)
    for gone in [d for d in known if d and d.rpartition("/")[0] == rel and d not in present_dirs]:
        _drop_tree(disk, gone)


def _changed_dirs(repo_root: Path, recorded: dict[str, int]) -> set[str]:
    """Directories whose mtime moved or that vanished since the baseline: their listings must be re-read."""
    moved: set[str] = set()
    for rel, mtime in recorded.items():
        try:
            if (repo_root / rel).stat().st_mtime_ns != mtime:
                moved.add(rel)
        except OSError:
            moved.add(rel)
    return moved


def _status_from(repo_root, idx, disk, stat_cache, dirty, compare):
    staged, modified, deleted, untracked = [], [], [], []
    for rel, entry in idx.entries.items():
        if rel not in disk and not (repo_root / rel).exists():
            deleted.append(rel)
            stat_cache.pop(rel, None)
        elif entry.get("staged"):
            staged.append(rel)
        else:
            key = (entry["size"], entry["mtime_ns"])
            cached = stat_cache.get(rel)
            if cached is None or cached[0] != key or rel in dirty or _under(rel, dirty):
                cached = stat_cache[rel] = (key, compare(str(repo_root / rel), *key))
            if not cached[1]:
                modified.append(rel)
    untracked.extend(rel for rel in disk if rel not in idx.entries)
    return staged, modified, deleted, untracked


def _under(rel: str, dirty: set[str]) -> bool:
    parts = rel.split("/")
    return any("/".join(parts[:i]) in dirty for i in range(1, len(parts)))

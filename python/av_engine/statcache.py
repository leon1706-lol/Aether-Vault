"""Lets the native launcher reprint the last `status` / `add .` when nothing has changed.

The daemon records, as the command runs, the names in every folder it walks and the size and time of every file
it stats. `src/launcher/av_launcher.cpp` compares that with the disk and prints the recorded output only
if all of it still matches; any difference, however small, goes to Python. Ignore rules are applied here alone."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path

from av_engine.daemon_common import user_runtime_dir
from av_engine.fsutil import atomic_write_text

#: Their content decides the output, so they are watched besides the tracked files.
CONTROL_FILES = (".av/index", ".av/HEAD", ".av/config", ".avignore", ".gitignore")


def command_key(argv: list[str]) -> str | None:
    """`status` or `add` when this exact call may be cached."""
    rest = list(argv)
    while rest and rest[0].startswith("--"):
        rest = rest[2:] if rest[0] == "--output" else rest[1:]
    return {("status",): "status", ("add", "."): "add"}.get(tuple(rest))


def cache_file(cwd: str, key: str) -> Path:
    """In the user's own runtime folder, never in the repository: a record planted in an unpacked repository
    would otherwise decide what `av status` prints."""
    digest = hashlib.sha256(f"{cwd}|{key}".encode("utf-8", "surrogateescape")).hexdigest()[:16]
    return user_runtime_dir() / f"statcache-{digest}.json"


def _contents(repo_root: Path) -> list[bytes | None]:
    out = []
    for name in CONTROL_FILES:
        try:
            out.append((repo_root / name).read_bytes())
        except FileNotFoundError:
            out.append(None)
    return out


def _stat(path: Path) -> list[int] | None:
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return None
    return [info.st_size, info.st_mtime_ns]


class Recording:
    """What one command looked at. Recording it as the command goes costs no second walk, and a change made
    after a look shows up as a difference later."""

    def __init__(self, repo_root: Path):
        self.root = repo_root
        self.prefix = os.path.join(str(repo_root), "")
        self.dirs: dict[str, list[str]] = {}
        self.files: dict[str, list[int] | None] = {}
        self.contents = _contents(repo_root)

    def _relative(self, path: Path | str) -> str:
        # Every walked path starts with the root; pathlib's relative_to would cost more than the walk itself.
        return str(path)[len(self.prefix):].replace(os.sep, "/")

    def folder(self, folder: Path, subfolders: list[str], files: list[str]) -> None:
        self.dirs[self._relative(folder)] = sorted([f"{d}/" for d in subfolders] + files)

    def file(self, path: str, meta: dict) -> None:
        self.files[self._relative(path)] = [meta["size"], meta["mtime_ns"]] if meta["exists"] else None


@contextlib.contextmanager
def recording(repo_root: Path):
    """Yields what the command inside looks at, or None when this call must not be cached."""
    from av_engine import fswatch
    from av_engine import observe

    seen = None
    if not fswatch.enabled():  # the monitor skips the walk that would be recorded
        with contextlib.suppress(OSError):
            seen = Recording(repo_root)
    observe.observer = seen
    try:
        yield seen
    finally:
        observe.observer = None


def _covered(seen: Recording, name: str) -> bool:
    """Whether a change to a tracked file the command never stat'ed could still not go unnoticed."""
    parts = name.split("/")
    for depth in range(len(parts)):
        listing = seen.dirs.get("/".join(parts[:depth]))
        if listing is None:
            return False  # a folder the walk skips: its contents are not watched
        if depth == len(parts) - 1:
            return True  # its folder is listed, so appearing or disappearing shows
        if f"{parts[depth]}/" not in listing:
            return True  # the whole folder is gone, and its parent listing shows when it returns
    return False  # pragma: no cover - the loop always returns for a non-empty name


def save(repo_root: Path, key: str, seen: Recording, request: dict, stdout: str, stderr: str, cli_version: str) -> None:
    """Records the run, unless it changed something or said something on stderr that must not repeat."""
    cwd = Path(request.get("cwd") or repo_root)
    try:
        inside = cwd.resolve().relative_to(repo_root.resolve()).as_posix()
        if stderr or _contents(repo_root) != seen.contents or ("" if inside == "." else inside) not in seen.dirs:
            return
        entries = json.loads(seen.contents[0]).get("entries", {}) if seen.contents[0] else {}
        if not all(name in seen.files or _covered(seen, name) for name in entries):
            return
        files = {**seen.files, **{name: _stat(repo_root / name) for name in CONTROL_FILES}}
        record = {"cli_version": cli_version, "argv": request["argv"], "cwd": request.get("cwd"),
                  "env": request.get("env"), "isatty": request.get("isatty"), "stdout": stdout,
                  "files": files, "dirs": seen.dirs}
        path = cache_file(record["cwd"], key)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(record, ensure_ascii=False), durable=False)
    except (OSError, ValueError):
        return

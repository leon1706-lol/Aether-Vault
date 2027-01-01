"""`av gc --local`: delete local objects nothing refers to. Commits are never deleted."""
from __future__ import annotations

import re
import time
from pathlib import Path

from av_engine import objstore
from av_engine.fsutil import RepoLock
from av_engine.integrity import stored_objects

_ID = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
# Documents that name other objects (improver manifests, policy packs, plans) are small JSON.
_MAX_DOCUMENT = 4 * 1024 * 1024


def _ids_in(data: bytes) -> set[str]:
    return {match.decode() for match in _ID.findall(data)}


def roots(repo_root: Path) -> set[str]:
    """Every object id named anywhere in `.av/` outside the object store (commits, index, stashes, queues and every
    AV Main file alike, so metadata this edition does not understand still keeps its objects), plus `handoff.avh`."""
    av_dir = repo_root / ".av"
    found: set[str] = set()
    for path in av_dir.rglob("*"):
        top = path.relative_to(av_dir).parts[0]
        # Lock files cannot be read while held (we hold one). Any other unreadable file aborts the collection.
        if top == "objects" or top == "lock" or top.endswith(".lock") or not path.is_file():
            continue
        found |= _ids_in(path.read_bytes())
    handoff = repo_root / "handoff.avh"
    if handoff.is_file():
        found |= _ids_in(handoff.read_bytes())
    return found


def reachable(repo_root: Path) -> set[str]:
    """`roots`, plus what the JSON documents among them refer to."""
    seen = roots(repo_root)
    pending = list(seen)
    while pending:
        path = objstore.object_file(repo_root, pending.pop())
        try:
            if path.stat().st_size > _MAX_DOCUMENT:
                continue
            data = b"".join(objstore.iter_object(path))
        except (OSError, ValueError):
            continue
        if data[:1] in (b"{", b"["):
            new = _ids_in(data) - seen
            seen |= new
            pending.extend(new)
    return seen


def _leftovers(repo_root: Path):
    """Temp and partial files an interrupted write left behind."""
    root = repo_root / ".av" / "objects"
    yield from (p for p in root.rglob("*") if p.is_file() and "." in p.name)


def collect(repo_root: Path, *, grace_seconds: float, dry_run: bool = False) -> dict:
    cutoff = time.time() - grace_seconds
    removed, temp_files, freed, kept_young = 0, 0, 0, 0
    with RepoLock(repo_root):
        keep = reachable(repo_root)
        stored = list(stored_objects(repo_root))
        candidates = [(path, False) for digest, path in stored if digest not in keep]
        referenced = len(stored) - len(candidates)
        candidates += [(path, True) for path in _leftovers(repo_root)]
        for path, is_temp in candidates:
            try:
                stat = path.stat()  # re-read just before deleting: a writer may have touched it
                if stat.st_mtime > cutoff:
                    kept_young += 1
                    continue
                if not dry_run:
                    path.unlink()
            except FileNotFoundError:
                continue
            freed += stat.st_size
            temp_files += is_temp
            removed += not is_temp
    return {"dry_run": dry_run, "objects_removed": removed, "temp_files_removed": temp_files,
            "bytes_freed": freed, "kept_within_grace": kept_young, "kept_referenced": referenced}

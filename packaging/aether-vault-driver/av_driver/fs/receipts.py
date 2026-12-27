"""Proof of what a mount served (`driver-receipt-1.0`): for every file it was asked for, its hash and whether all of it or
only parts were read. Written as it goes, so a crash leaves an honest `complete: false`.

A receipt says what the mount handed out, never what a program then did with it."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import receipt as rule
from av_sdk import storage
from av_sdk.storage import FileEntry

SCHEMA = "driver-receipt-1.0"
VERSION = 1
FLUSH_EVERY = 2.0
WRITE_SHARE = 20  # the next write waits this many times as long as the last one took


class Receipt:
    def __init__(self, path: Path | None, header: dict[str, Any], clock: Callable[[], float] = time.time) -> None:
        self.path, self.header, self._clock = path, header, clock
        self._files: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._writing = threading.Lock()  # one write at a time, so an older document never lands last
        self._next = 0.0

    def note(self, commit: str, entry: FileEntry, offset: int, length: int) -> None:
        """`length` bytes from `offset` of `entry` were handed out (0 bytes of an empty file count as reading it)."""
        now = self._clock()
        with self._lock:
            row = self._files.get((commit, entry.path))
            if row is None:
                row = self._files[commit, entry.path] = {"hash": entry.hash, "size": entry.size, "ranges": [], "first": now}
            row["ranges"] = rule.add(row["ranges"], offset, min(offset + length, entry.size))
            row["last"] = now
            due = now >= self._next
            if due:
                self._next = float("inf")  # this thread writes; the others go on
        if due:
            self.flush()

    def document(self, complete: bool = False) -> dict[str, Any]:
        with self._lock:
            files = [{"commit": commit, "path": path, "hash": row["hash"], "size": row["size"],
                      "read": rule.status(row["ranges"], row["size"]), "bytes": rule.covered(row["ranges"]),
                      "ranges": [list(r) for r in row["ranges"]], "first": row["first"], "last": row["last"]}
                     for (commit, path), row in sorted(self._files.items())
                     if rule.status(row["ranges"], row["size"]) != "none"]
        return {**self.header, "version": VERSION, "schema": SCHEMA, "complete": complete, "written": self._clock(), "files": files}

    def flush(self, complete: bool = False) -> None:
        if self.path is None:
            self._next = self._clock() + FLUSH_EVERY
            return
        with self._writing:
            started = self._clock()
            try:
                atomic_write_json(self.path, self.document(complete))
            except OSError:
                pass  # a full disk must never turn a read into an error; the next flush tries again
            finally:  # a receipt of many files is slow to write: written less often, it never costs more than a twentieth
                ended = self._clock()
                self._next = ended + max(FLUSH_EVERY, (ended - started) * WRITE_SHARE)


def load(path: Path) -> dict[str, Any]:
    data = read_versioned(path, VERSION, {})
    if data.get("schema") != SCHEMA:
        raise DriverError("validation", f"{path} is not an AV Driver receipt")
    return data


def verify(document: dict[str, Any], repository: Any | None) -> dict[str, Any]:
    """Checks the signature, and against `repository` that every commit exists and holds each file with that hash."""
    signed, reason = storage.verify_document(document) if "signature" in document else (False, "unsigned")
    problems: list[str] = [] if signed or reason == "unsigned" else [f"signature: {reason}"]
    checked = 0
    if repository is not None:
        snapshots: dict[str, Any] = {}
        for item in document.get("files", []):
            commit = str(item.get("commit"))
            try:
                if commit not in snapshots:
                    snapshots[commit] = repository.resolve(commit)
            except storage.StorageError as error:
                problems.append(f"commit {commit[:12]}: {error}")
                snapshots[commit] = None
            snapshot = snapshots[commit]
            if snapshot is None:
                continue
            entry = snapshot.files.get(str(item.get("path")))
            if entry is None:
                problems.append(f"{item.get('path')} is not in commit {commit[:12]}")
            elif entry.hash != item.get("hash") or entry.size != item.get("size"):
                problems.append(f"{item.get('path')} differs from commit {commit[:12]}")
            else:
                checked += 1
    return {"ok": not problems, "signed": signed, "signature": reason, "complete": bool(document.get("complete")),
            "files": len(document.get("files", [])), "checked": checked, "problems": problems}

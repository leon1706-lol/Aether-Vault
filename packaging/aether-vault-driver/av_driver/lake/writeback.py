"""Write-back to a data source: finished files are uploaded on condition that the source still holds what was seen. A file
someone else changed is never overwritten; ours goes beside it under a conflict name. The same shape as `fs.writeback.Writer`."""
from __future__ import annotations

import datetime
import hashlib
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from av_driver.core import faults
from av_driver.errors import DriverError
from av_driver.fs.writeback import SETTLE_SECONDS, UNSENT_LIMIT, temporary
from av_driver.lake.blocks import BLOCK
from av_driver.lake.listing import entry_of, version_of
from av_driver.rules import lake as rule
from av_driver.rules import writeback as write_rule


class Seen:
    """path -> the version each file had when this folder first showed it, kept across restarts, so a change that waited
    is still compared with what it was made from."""

    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS seen (path TEXT PRIMARY KEY, version TEXT)")
        self._lock = threading.Lock()

    def load(self, listed: dict[str, str], changed: set[str]) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            for (path,) in self._db.execute("SELECT path FROM seen").fetchall():
                if path not in changed:
                    self._db.execute("DELETE FROM seen WHERE path=?", (path,))
            self._db.executemany("INSERT OR IGNORE INTO seen VALUES (?,?)",
                                 ((p, v) for p, v in listed.items() if p not in changed))
            self._db.execute("COMMIT")

    def get(self, path: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT version FROM seen WHERE path=?", (path,)).fetchone()
        return None if row is None else str(row[0])

    def set(self, path: str, version: str | None) -> None:
        with self._lock:
            if version is None:
                self._db.execute("DELETE FROM seen WHERE path=?", (path,))
            else:
                self._db.execute("INSERT OR REPLACE INTO seen VALUES (?,?)", (path, version))

    def close(self) -> None:
        with self._lock:
            self._db.close()


class Uploader:
    def __init__(self, overlay: Any, source: Any, errors: Any, *, sync: bool = False, settle: float = SETTLE_SECONDS,
                 limit: int = UNSENT_LIMIT, changed: Callable[[], None] = lambda: None) -> None:
        self.overlay, self.source, self._errors = overlay, source, errors
        self.settle, self.limit, self.changed = settle, limit, changed
        self.uploaded: list[str] = []
        self._sent: set[str] = set()
        self.conflicts: list[dict[str, str]] = []
        self.last_error: str | None = None
        self.online = True
        self._stop = threading.Event()
        self.paused = False  # quiet mode: uploads wait, unless the room for unsent data is half used
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self.seen = Seen(overlay.root / "seen.sqlite")
        self.seen.load({p: version_of(e) for p, e in overlay.snapshot.files.items()}, set(overlay.changes()))
        overlay.gate = self.gate
        if sync:
            overlay.on_fsync = self.sync_file

    # -- one round ---------------------------------------------------------------------------------------------

    def _ready(self, final: bool, wanted: str | None) -> list[str]:
        """The changed paths that are finished: files closed and quiet, then deletions and renames of a calm folder."""
        states = self.overlay.upper_states()
        changes = self.overlay.changes()
        wait = 0.0 if final else self.settle
        ready = [p for p, (opened, idle, _v) in states.items()
                 if p in changes and (p == wanted or (opened == 0 and idle >= wait and not temporary(p)))]
        if final or time.time() - self.overlay.last_change >= wait:
            ready += [p for p in changes if p not in states and not temporary(p)]
        return ready

    def run_once(self, final: bool = False, wanted: str | None = None) -> None:
        """Sends what is finished. A failure leaves the file where it is for the next round."""
        with self._lock:
            done = 0
            try:
                ready = self._ready(final, wanted)
                # new content before deletions: a rename never has a moment with neither name
                for path in sorted(ready, key=lambda p: p not in self.overlay.view):
                    if path in self.overlay.view:
                        self._upload(path)
                    else:
                        self._delete(path)
                    done += 1
                self.last_error, self.online = None, True
            except (DriverError, OSError) as error:
                self.last_error, self.online = str(error), False
            except self._errors as error:
                self.last_error, self.online = str(error), getattr(error, "reason", "") != "unavailable"
            finally:
                self.overlay.thaw()
        if done:
            self.changed()

    def _now(self, path: str) -> Any:
        found = self.source.stat(path)
        return None if found is None else entry_of(path, found.size, found.version)

    def _same(self, path: str, there: Any, local: Path) -> bool:
        """The source already holds exactly our bytes (an upload that was not recorded before a crash)."""
        if there is None or there.size != local.stat().st_size:
            return False
        with open(local, "rb") as handle:
            for start in range(0, there.size, BLOCK):
                theirs = self.source.read(path, version_of(there), start, min(BLOCK, there.size - start))
                if hashlib.sha256(theirs).digest() != hashlib.sha256(handle.read(BLOCK)).digest():
                    return False
        return True

    def _adopt(self, committed: dict[str, str], found: dict[str, Any]) -> None:
        """`found` (path -> entry or None) is what the source holds now for these paths."""
        files = dict(self.overlay.snapshot.files)
        for path, entry in found.items():
            if entry is None:
                files.pop(path, None)
            else:
                files[path] = entry
            self.seen.set(path, None if entry is None else version_of(entry))
        self.overlay.adopt_commit(replace(self.overlay.snapshot, files=files), committed)

    def _upload(self, path: str) -> None:
        if self.overlay.view[path][0] == "b":
            self.overlay.materialize(path)  # a renamed file: a source has no rename
        state = self.overlay.upper_states()[path][2]
        local = self.overlay.freeze([path])[path]
        size = local.stat().st_size
        expected = self.seen.get(path)
        faults.point("lake.before-upload")
        try:
            version = self.source.put(path, local, expected)
        except self._errors as error:
            if getattr(error, "reason", "") != "conflict":
                raise
            there = self._now(path)
            if self._same(path, there, local):
                self._adopt({path: state}, {path: there})
                return
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
            aside = rule.conflict_name(path, stamp)
            version = self.source.put(aside, local, None)
            self.conflicts.append({"path": path, "kept_as": aside,
                                   "message": f"'{path}' was changed by someone else; yours is saved as '{aside}'"})
            self._seed(aside, version, local)
            self._adopt({path: state}, {path: there, aside: entry_of(aside, size, version)})
            return
        faults.point("lake.after-upload")
        self._seed(path, version, local)
        self.uploaded.append(path)
        self._sent.add(path)
        self._adopt({path: state}, {path: entry_of(path, size, version)})

    def _seed(self, path: str, version: str, local: Path) -> None:
        try:
            self.overlay.blocks.seed(path, version, local)
        except (DriverError, OSError):
            pass  # only the cache: the next read downloads it

    def _delete(self, path: str) -> None:
        expected = self.seen.get(path)
        kept = None
        if expected is not None:
            try:
                self.source.delete(path, expected)
            except self._errors as error:
                if getattr(error, "reason", "") != "conflict":
                    raise
                kept = self._now(path)
                self.conflicts.append({"path": path, "kept_as": path,
                                       "message": f"'{path}' was changed by someone else, so it was not deleted"})
        if kept is None:
            self.uploaded.append(path)
        self._adopt({path: ""}, {path: kept})

    # -- limits and fsync --------------------------------------------------------------------------------------

    def unsent_bytes(self) -> int:
        """Finished files the source lacks. A file still being written doesn't count, or it could never finish."""
        return sum((self.overlay.files_dir / str(self.overlay.view[p][1])).stat().st_size
                   for p, state in self.overlay.upper_states().items() if state[0] == 0 and not temporary(p))

    def gate(self, incoming: int) -> None:
        while not write_rule.may_write(self.unsent_bytes(), incoming, self.limit):
            if self._stop.wait(0.2):
                raise DriverError("disk_full", "too much is waiting to be sent and the mount is closing")

    def sync_file(self, path: str) -> None:
        """`--sync`: returns when the source has this file, or says why it has not."""
        with self._lock:
            self._sent.discard(path)
            self.run_once(wanted=path)
        if self.last_error or (path in self.overlay.changes() and path not in self._sent):
            raise DriverError("unavailable_offline", f"the source doesn't have {path} yet: {self.last_error or 'it is waiting'}")

    # -- running -----------------------------------------------------------------------------------------------

    def start(self, every: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop.wait(every):
                if not self.paused or self.unsent_bytes() * 2 >= self.limit:
                    self.run_once()

        self._thread = threading.Thread(target=loop, name="lake-upload", daemon=True)
        self._thread.start()

    def stop(self, final: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(120)
        if final:
            self.run_once(final=True)
        self.seen.close()

    def pending(self) -> dict[str, Any]:
        return {"local": sorted(self.overlay.changes()), "unsent_commits": 0}

    def status(self) -> dict[str, Any]:
        return {"online": self.online, "uploaded": len(self.uploaded), "conflicts": list(self.conflicts),
                "last_error": self.last_error, "unsent_bytes": self.unsent_bytes(), **self.pending()}



"""The pinned bytes of a source, kept in blocks in the shared cache. A block is verified against its own hash on every first
use, and the whole file against the hash recorded at its first full download."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.rules import lake as rule

BLOCK = 4 * 1024 * 1024
KEPT_OPEN = 8  # blocks: the kernel asks for 128 KiB at a time, so a block is read some thirty times over
_REASONS = {"changed": "integrity_failed", "conflict": "integrity_failed", "not_found": "not_found", "denied": "access_denied",
            "read_only": "read_only", "private_address": "validation", "invalid": "validation"}


def as_driver_error(error: Exception) -> DriverError:
    """A source's refusal in the Driver's terms."""
    return DriverError(_REASONS.get(str(getattr(error, "reason", "")), "unavailable_offline"), str(error))


class Blocks:
    """Also answers what the mount table asks of a transfer engine and object service: counters, what is waiting, `close`."""

    def __init__(self, source: Any, cache: Cache, scope: str, folder: Path, *, offline: bool = False, errors: Any = None,
                 limiter: Any = None, workers: int = 4, ahead: int = 0) -> None:
        self.source, self.cache, self.scope, self.offline = source, cache, scope, offline
        self.limiter, self.ahead = limiter, 0 if offline else ahead
        self.pin: str | None = None  # `--guarantee complete`: every block fetched from now on is protected
        self.hits = self.misses = self.failures = self.transfers = 0
        self.seconds = 0.0
        self.recent: deque[dict[str, Any]] = deque(maxlen=50)
        self.stats = self
        self._pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="lake") if self.ahead else None
        self._waiting = 0
        self._next: dict[str, int] = {}  # where a sequential reader of a file would continue
        self._errors = errors or Exception
        folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._busy: dict[tuple[str, int], threading.Lock] = {}
        self._open: OrderedDict[tuple[str, str, int], tuple[str, Any, Any]] = OrderedDict()  # block -> digest, lease, file
        self._running: dict[tuple[str, str], tuple[int, Any]] = {}  # (path, version) -> (blocks hashed, the hash so far)
        self._hashing = threading.Lock()
        self._index = sqlite3.connect(folder / "blocks.sqlite", check_same_thread=False, isolation_level=None)
        self._index.execute("PRAGMA journal_mode=WAL")  # a lost last entry is only a second download
        self._index.execute("PRAGMA synchronous=NORMAL")
        self._index.execute("CREATE TABLE IF NOT EXISTS blocks (path TEXT, version TEXT, n INTEGER, digest TEXT, "
                            "PRIMARY KEY (path, version, n))")
        self._index.execute("CREATE TABLE IF NOT EXISTS whole (path TEXT, version TEXT, digest TEXT, PRIMARY KEY (path, version))")
        # the blocks of a file whose hash was recorded: each is then checked by itself when it is fetched again
        self._index.execute("CREATE TABLE IF NOT EXISTS verified (path TEXT, version TEXT, n INTEGER, digest TEXT, "
                            "PRIMARY KEY (path, version, n))")
        self.fetched = 0

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            while self._open:
                self._shut(self._open.popitem()[1])
            self._index.close()

    def _shut(self, opened: tuple[str, Any, Any]) -> None:
        _digest, lease, handle = opened
        handle.close()
        lease.close()

    def waiting(self) -> int:
        return self._waiting

    def snapshot(self) -> dict[str, float]:
        return {"finished": self.transfers, "failed": self.failures, "cancelled": 0, "retries": 0, "seconds": self.seconds,
                "bytes": self.fetched, "integrity_failures": 0}

    def complete(self, path: str, version: str, size: int) -> bool:
        """Every block of the file is on this computer."""
        for n in range((size + BLOCK - 1) // BLOCK):
            with self._lock:
                row = self._index.execute("SELECT digest FROM blocks WHERE path=? AND version=? AND n=?",
                                          (path, version, n)).fetchone()
            lease = None if row is None else self.cache.open(self.scope, str(row[0]))
            if lease is None:
                return False
            lease.close()
        return True

    def _fetch_ahead(self, path: str, version: str, size: int, first: int) -> None:
        def fetch(n: int) -> None:
            try:
                self._block(path, version, size, n, 0, 0)
            except DriverError:
                pass  # the read that needs it reports it
            finally:
                with self._lock:
                    self._waiting -= 1

        assert self._pool is not None
        for n in range(first, min(first + self.ahead, (size + BLOCK - 1) // BLOCK)):
            with self._lock:
                self._waiting += 1
            self._pool.submit(fetch, n)

    def recorded(self, path: str, version: str) -> str | None:
        """The whole file's hash, once it has been downloaded in full."""
        with self._lock:
            row = self._index.execute("SELECT digest FROM whole WHERE path=? AND version=?", (path, version)).fetchone()
        return None if row is None else str(row[0])

    def read(self, path: str, version: str, size: int, offset: int, length: int) -> bytes:
        end = min(size, offset + max(0, length))
        out = bytearray()
        for n in range(offset // BLOCK, (end + BLOCK - 1) // BLOCK if end > offset else 0):
            start = max(0, offset - n * BLOCK)
            out += self._block(path, version, size, n, start, end - n * BLOCK - start)
        if self._pool is not None and out:
            sequential = self._next.get(path, 0) == offset
            self._next[path] = end
            if sequential and (end % BLOCK == 0 or offset % BLOCK == 0):
                self._fetch_ahead(path, version, size, (end + BLOCK - 1) // BLOCK)
        return bytes(out)

    def _kept(self, path: str, version: str, n: int, start: int = 0, count: int = BLOCK) -> bytes | None:
        """The asked part of a block that is here: a small read must not cost the whole block."""
        key = (path, version, n)
        with self._lock:
            opened = self._open.get(key)
            if opened is not None and self.cache.may_read(self.scope, opened[0]):
                self._open.move_to_end(key)
                opened[2].seek(start)
                return opened[2].read(count)
            row = self._index.execute("SELECT digest FROM blocks WHERE path=? AND version=? AND n=?", (path, version, n)).fetchone()
        lease = None if row is None else self.cache.open(self.scope, str(row[0]))
        if lease is None:
            return None
        if self.pin is not None:
            self.cache.pin(self.pin, str(row[0]))
        handle = open(lease.path, "rb")
        handle.seek(start)
        data = handle.read(count)
        if self.cache.verify == "always":  # every read checks the bytes again, so nothing is kept open
            handle.close()
            lease.close()
            return data
        with self._lock:
            if key in self._open:
                self._shut(self._open.pop(key))
            self._open[key] = (str(row[0]), lease, handle)
            while len(self._open) > KEPT_OPEN:
                self._shut(self._open.popitem(last=False)[1])
        return data

    def _block(self, path: str, version: str, size: int, n: int, start: int = 0, count: int = BLOCK) -> bytes:
        with self._lock:
            busy = self._busy.setdefault((path, n), threading.Lock())
        with busy:
            found = self._kept(path, version, n, start, count)
            if found is not None:
                self.hits += 1
                return found
            self.misses += 1
            if self.offline:
                raise DriverError("unavailable_offline", f"{path} is not on this computer, and this mount is offline")
            wanted = min(BLOCK, size - n * BLOCK)
            if self.limiter is not None:
                self.limiter.acquire(wanted)
            started = time.monotonic()
            try:
                data = bytes(self.source.read(path, version, n * BLOCK, wanted))
            except self._errors as error:
                self.failures += 1
                raise as_driver_error(error) from error
            took = time.monotonic() - started
            self.transfers, self.seconds = self.transfers + 1, self.seconds + took
            self.recent.append({"digest": f"{version}\n{path}", "bytes": len(data), "waited": 0.0, "checking": 0.0,
                                "fetching": took, "compressed": False})
            if len(data) != wanted:
                raise DriverError("integrity_failed", f"{path} changed in the source (it is {len(data)} bytes there, not {wanted})")
            digest = hashlib.sha256(data).hexdigest()
            self._same_block(path, version, n, digest)
            self._keep(path, version, n, data, digest)
            with self._lock:
                self.fetched += len(data)
            self._check_whole(path, version, size, n, data)
            return data[start:start + count]

    def _keep(self, path: str, version: str, n: int, data: bytes, digest: str = "") -> None:
        digest = digest or hashlib.sha256(data).hexdigest()
        self.cache.partial_dir().mkdir(parents=True, exist_ok=True)
        part = self.cache.partial_dir() / f"lake-{digest}-{os.getpid()}-{threading.get_ident()}"
        part.write_bytes(data)
        try:
            if self.pin is not None:
                self.cache.pin(self.pin, digest)
            self.cache.adopt(part, digest, self.scope, move=True, hashed=True)  # these bytes were hashed just now
        finally:
            part.unlink(missing_ok=True)
        with self._lock:
            self._index.execute("INSERT OR REPLACE INTO blocks VALUES (?,?,?,?)", (path, version, n, digest))

    def _same_block(self, path: str, version: str, n: int, digest: str) -> None:
        """A block of a version never changes: one fetched again is checked by itself against what it was."""
        with self._lock:
            row = self._index.execute("SELECT digest FROM verified WHERE path=? AND version=? AND n=? UNION ALL "
                                      "SELECT digest FROM blocks WHERE path=? AND version=? AND n=?",
                                      (path, version, n) * 2).fetchone()
        if not rule.record_holds(None if row is None else str(row[0]), digest):
            raise DriverError("integrity_failed", f"{path} is not what it was when it was first downloaded")

    def seed(self, path: str, version: str, local: Path) -> None:
        """What was just uploaded is kept, so reading it back downloads nothing."""
        size = local.stat().st_size
        with open(local, "rb") as handle:
            for n, data in enumerate(iter(lambda: handle.read(BLOCK), b"")):
                self._keep(path, version, n, data)
        self._check_whole(path, version, size)

    def _check_whole(self, path: str, version: str, size: int, n: int = -1, data: bytes = b"") -> None:
        """Records the file's hash once all of it has been here. Blocks arriving in order are hashed as they come."""
        count = (size + BLOCK - 1) // BLOCK
        key = (path, version)
        with self._hashing:
            with self._lock:
                if self._index.execute("SELECT COUNT(*) FROM verified WHERE path=? AND version=?", key).fetchone()[0] >= count:
                    return
            done, hashed = self._running.get(key) or (0, hashlib.sha256())
            while done < count:
                part = data if done == n else self._kept(path, version, done)
                if part is None:
                    self._running[key] = (done, hashed)
                    return
                hashed.update(part)
                done += 1
            self._running.pop(key, None)
            got = hashed.hexdigest()
            declared = getattr(self.source, "content_hash", None)
            with self._lock:
                wanted = declared(path, version) if declared else None
                if wanted and got != wanted:
                    self._index.execute("DELETE FROM blocks WHERE path=? AND version=?", key)
                    raise DriverError("integrity_failed", f"{path} does not match the hash the source declares for it")
                if not rule.record_holds(self.recorded(path, version), got):
                    self._index.execute("DELETE FROM blocks WHERE path=? AND version=?", key)
                    raise DriverError("integrity_failed", f"{path} is not what it was when it was first downloaded")
                self._index.execute("INSERT OR IGNORE INTO whole VALUES (?,?,?)", (path, version, got))
                self._index.execute("INSERT OR REPLACE INTO verified SELECT * FROM blocks WHERE path=? AND version=?", key)

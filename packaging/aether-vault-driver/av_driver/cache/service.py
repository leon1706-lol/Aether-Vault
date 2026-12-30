"""Cache and transfer engine together: ask for an object, get a lease on verified bytes."""
from __future__ import annotations

import os
import shutil
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from concurrent.futures import Future
from pathlib import Path
from typing import BinaryIO

from av_driver.cache.memory import MAX_PIECE, MemoryCache
from av_driver.cache.store import Cache, Lease
from av_driver.errors import DriverError
from av_driver.io import transfers
from av_driver.io.engine import Engine
from av_driver.rules import admission
from av_sdk.storage import StorageError


KEPT_OPEN = 16
REFUSALS = ("auth_failed", "account_locked", "tenant_denied", "scope_denied")


class Temporary:
    """Like a `Lease`, for an object that is larger than the cache: the file belongs to the service that downloaded it."""

    def __init__(self, digest: str, path: Path) -> None:
        self.digest, self.path = digest, path

    def close(self) -> None:
        pass  # the service deletes the file when it is closed

    def __enter__(self) -> "Temporary":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class ObjectService:
    """`scope` is the caller's right to read: whoever builds the service has resolved a commit with that caller's own
    credential and found the object in it. Nobody else's cached bytes are served without that."""

    def __init__(self, cache: Cache, engine: Engine, scope: str, memory: MemoryCache | None = None) -> None:
        if engine.dest_dir != cache.partial_dir():
            raise DriverError("validation", "the engine must download into the cache's partial folder")
        self.cache, self.engine, self.scope, self.memory = cache, engine, scope, memory
        # A torn file after a power cut is found by its hash, except where size and date are trusted (`verify=stamp`).
        engine.durable = cache.verify == "stamp"
        self.hits = self.misses = 0  # for metrics; a lost count under load would not matter
        # Pieces read lately stay open with their lease (given up when the cache needs room), so that a program reading in small steps does not pay for opening
        # the file every time. Not with `verify=always`, which hashes the object each time it is opened.
        self._open: OrderedDict[str, tuple[Lease, BinaryIO, threading.Lock]] = OrderedDict()
        self._open_lock = threading.Lock()
        # Objects larger than the whole cache budget: verified, kept for this reader alone and deleted on close.
        self._oversize: dict[str, Path] = {}
        self._oversize_lock = threading.Lock()
        # Pieces asked for in batches: who to tell, and which of them no request has taken yet.
        self._batched: dict[str, Future[str]] = {}
        self._untaken: set[str] = set()
        self._batch_lock = threading.Lock()
        # One reader at a time takes a piece from the local repository; the others find it in the cache.
        self._taking: dict[str, threading.Lock] = {}
        self._taking_lock = threading.Lock()
        cache.holders.append(self.close)

    def get(self, digest: str, size: int, cls: int = admission.FOREGROUND, timeout: float | None = None) -> Lease | Temporary:
        """A lease on the verified object: from the cache when this scope may read it, otherwise downloaded first (the download
        with this scope's own credential is what proves its right). `know` skips the download for bytes another scope cached."""
        if size > self.cache.budget:
            return self._temporary(digest, size, cls, timeout)
        lease = self.cache.open(self.scope, digest)
        if lease is not None:
            self.hits += 1
            return lease
        self.misses += 1
        if not self._from_batch(digest, size, cls, timeout) and not self._take_local(digest, size):
            try:
                path = self.engine.submit(digest, size, cls).result(timeout)
            except (DriverError, StorageError) as error:
                self._refused(error)
                raise
            self._take_over(path, digest)
        lease = self.cache.open(self.scope, digest)
        if lease is None:
            raise DriverError("integrity_failed", f"object {digest[:12]} could not be read back from the cache")
        return lease

    def _from_batch(self, digest: str, size: int, cls: int, timeout: float | None) -> bool:
        """One transfer for each piece: a reader joins the batch that is fetching it, or takes a piece still in line out of
        it and fetches that one now. True when the piece has arrived this way."""
        with self._batch_lock:
            future = self._batched.get(digest)
            if future is None:
                return False
            taken = digest in self._untaken
            self._untaken.discard(digest)
        if taken:
            self._adopt_when_done(self.engine.submit(digest, size, cls), digest, future)
        try:
            future.result(timeout)
        except (DriverError, StorageError):  # the ordinary way says what is wrong
            return False
        return True

    def _temporary(self, digest: str, size: int, cls: int, timeout: float | None) -> Temporary:
        with self._oversize_lock:
            path = self._oversize.get(digest)
            if path is None or not path.is_file():
                if shutil.disk_usage(self.cache.root).free - size < self.cache.min_free:
                    raise DriverError("disk_full", f"no room on disk for an object of {size} bytes")
                self.misses += 1
                try:
                    got = self.engine.submit(digest, size, cls).result(timeout)
                except (DriverError, StorageError) as error:
                    self._refused(error)
                    raise
                path = got.with_name(f"{digest}.own-{os.getpid()}-{id(self)}")
                got.replace(path)
                self._oversize[digest] = path
            else:
                self.hits += 1
            return Temporary(digest, path)

    def _refused(self, error: BaseException) -> None:
        """The registry no longer accepts this reader's credential: what it was granted earlier goes too."""
        if getattr(error, "code", "") in REFUSALS:
            self.cache.revoke(self.scope)

    def _take_local(self, digest: str, size: int) -> bool:
        """An object that lies as raw bytes in a local repository needs no transfer."""
        raw = getattr(self.engine.source, "raw_path_or_none", None)
        if raw is None:
            return False
        with self._taking_lock:
            lock = self._taking.setdefault(digest, threading.Lock())
        waited = not lock.acquire(blocking=False)
        if waited:
            lock.acquire()
        try:
            if waited and self.cache.may_read(self.scope, digest):
                return True
            started = time.monotonic()
            try:
                path = raw(digest)
                if path is None:
                    return False
                self.cache.adopt_local(path, digest, self.scope)
            except (OSError, StorageError):  # gone meanwhile, or not to be read: the transfer path says what is wrong
                return False
            self.engine.note_local(digest, size, time.monotonic() - started)
            return True
        finally:
            with self._taking_lock:
                self._taking.pop(digest, None)
            lock.release()

    def read(self, digest: str, size: int, offset: int, length: int) -> bytes:
        """`length` bytes of the object from `offset`, cut at its end. Small pieces are kept in memory after the first read."""
        offset = max(0, offset)
        if self.memory is not None:
            cached = self.memory.get(digest)
            if cached is not None and self.cache.may_read(self.scope, digest):
                return cached[offset:offset + max(0, length)]
        data = self._read_open(digest, offset, length)
        if data is not None:
            return data
        with self.get(digest, size) as lease:
            if self.memory is not None and size <= MAX_PIECE:
                data = lease.path.read_bytes()
                self.memory.put(digest, data)
                return data[offset:offset + max(0, length)]
            with open(lease.path, "rb") as handle:
                handle.seek(offset)
                data = handle.read(max(0, length))
        if self.cache.verify != "always":
            self._keep_open(digest)
        return data

    def read_into(self, digest: str, size: int, offset: int, view: memoryview) -> int:
        """`read`, into the caller's memory: from a piece that is open already no new object is made, which for reads of a
        megabyte is most of their cost. Returns how many bytes were written; fewer than the view holds only at the end."""
        offset = max(0, offset)
        if self.memory is None:
            done = self._into_open(digest, offset, view)
            if done is None and self.cache.verify != "always":
                self._keep_open(digest)  # a cached piece is read straight from its file, not through a new object first
                done = self._into_open(digest, offset, view)
            if done is not None:
                return done
        data = self.read(digest, size, offset, len(view))
        view[:len(data)] = data
        return len(data)

    def _into_open(self, digest: str, offset: int, view: memoryview) -> int | None:
        with self._open_lock:
            found = self._open.get(digest)
            if found is None:
                return None
            self._open.move_to_end(digest)
        _lease, handle, lock = found
        if not self.cache.may_read(self.scope, digest):
            return None
        with lock:
            if handle.closed:
                return None
            handle.seek(offset)
            self.hits += 1
            return handle.readinto(view) or 0

    def _read_open(self, digest: str, offset: int, length: int) -> bytes | None:
        """From a piece that is open already, or None. The right to read is asked every time."""
        with self._open_lock:
            found = self._open.get(digest)
            if found is None:
                return None
            self._open.move_to_end(digest)
        _lease, handle, lock = found
        if not self.cache.may_read(self.scope, digest):
            return None
        with lock:
            if handle.closed:
                return None
            handle.seek(offset)
            self.hits += 1
            return handle.read(max(0, length))

    def _keep_open(self, digest: str) -> None:
        lease = self.cache.open(self.scope, digest)
        if lease is None:
            return
        handle = open(lease.path, "rb")
        dropped = []
        with self._open_lock:
            if digest in self._open:
                dropped.append((lease, handle, threading.Lock()))
            else:
                self._open[digest] = (lease, handle, threading.Lock())
                while len(self._open) > KEPT_OPEN:
                    dropped.append(self._open.popitem(last=False)[1])
        for each in dropped:
            self._shut(*each)

    @staticmethod
    def _shut(lease: Lease, handle: BinaryIO, lock: threading.Lock) -> None:
        with lock:
            handle.close()
        lease.close()

    def close(self) -> None:
        """Lets go of every piece kept open."""
        with self._open_lock:
            kept, self._open = list(self._open.values()), OrderedDict()
        for each in kept:
            self._shut(*each)
        with self._oversize_lock:
            large, self._oversize = list(self._oversize.values()), {}
        for path in large:
            try:
                path.unlink(missing_ok=True)
            except OSError:  # Windows: still open somewhere; the sweep of `partial` removes it later
                pass

    def warm(self, pieces: Mapping[str, int], cls: int = admission.WARM) -> list[Future[str]]:
        """Starts downloads without waiting; each completed one is adopted into the cache by its callback. Many small pieces
        from a registry are asked for in batches."""
        missing = {d: n for d, n in pieces.items() if n <= self.cache.budget and not self.cache.may_read(self.scope, d)}
        if cls == admission.READAHEAD:
            self.cache.expect(pieces)
        futures: list[Future[str]] = []
        with self._batch_lock:
            already = [self._batched[d] for d in missing if d in self._batched]
            missing = {d: n for d, n in missing.items() if d not in self._batched}
        futures.extend(already)
        small = {d: n for d, n in missing.items() if n <= transfers.SMALL_PIECE}
        if len(small) >= transfers.BATCH_FROM and hasattr(self.engine.source, "download_objects_batch") \
                and self.engine.source.capabilities().batch_download:
            waiting: dict[str, Future[str]] = {d: Future() for d in small}
            with self._batch_lock:
                self._batched.update(waiting)
                self._untaken.update(waiting)
            for digest, future in waiting.items():
                future.add_done_callback(lambda _f, d=digest: self._batch_over(d))
            threading.Thread(target=self._batches, args=(small, waiting, cls), daemon=True, name="av-driver-batch").start()
            futures.extend(waiting.values())
            missing = {d: n for d, n in missing.items() if d not in small}
        for digest, size in missing.items():
            outer: Future[str] = Future()
            self._adopt_when_done(self.engine.submit(digest, size, cls), digest, outer)
            futures.append(outer)
        return futures

    def _adopt_when_done(self, inner: Future[Path], digest: str, outer: Future[str]) -> None:
        def done(finished: Future[Path]) -> None:
            try:
                self._take_over(finished.result(), digest)
                outer.set_result(digest)
            except BaseException as exc:
                self._refused(exc)
                outer.set_exception(exc)

        inner.add_done_callback(done)

    def _take_over(self, path: Path, digest: str) -> None:
        """Into the cache, without hashing again what the engine hashed while it arrived."""
        take = getattr(self.engine, "take_hash", None)
        self.cache.adopt(path, digest, self.scope, move=True, hashed=take is not None and take(path))

    def _batch_over(self, digest: str) -> None:
        with self._batch_lock:
            self._batched.pop(digest, None)
            self._untaken.discard(digest)

    def _batches(self, small: Mapping[str, int], waiting: Mapping[str, Future[str]], cls: int) -> None:
        digests = list(small)
        for start in range(0, len(digests), transfers.BATCH_FILES):
            with self._batch_lock:
                group = {d: small[d] for d in digests[start:start + transfers.BATCH_FILES] if d in self._untaken}
                self._untaken.difference_update(group)
            if not group:
                continue
            try:
                got = transfers.fetch_batch(self.engine.source, group, self.cache.partial_dir(), self.engine.limiter)
            except BaseException as exc:  # the batch as a whole: every piece of it is told why
                self._refused(exc)
                for digest in group:
                    waiting[digest].set_exception(exc)
                continue
            for digest, size in group.items():
                try:
                    if digest in got:
                        self.cache.adopt(self.cache.partial_dir() / digest, digest, self.scope, move=True)
                        waiting[digest].set_result(digest)
                    else:  # not in the answer: the ordinary way, which says what is wrong
                        self._adopt_when_done(self.engine.submit(digest, size, cls), digest, waiting[digest])
                except BaseException as exc:
                    waiting[digest].set_exception(exc)

    def know(self, digest: str) -> bool:
        """The caller found `digest` in a commit this scope resolved: if the bytes are already cached, grant the read without
        downloading again. False when they are not cached."""
        if not self.cache.path_of(digest).is_file():
            return False
        if not self.cache.may_read(self.scope, digest):  # asking is a read of the index, granting a write on every call
            self.cache.grant(self.scope, digest)
        return True

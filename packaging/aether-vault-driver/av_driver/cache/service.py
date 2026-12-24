"""Cache and transfer engine together: ask for an object, get a lease on verified bytes."""
from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import Future
from pathlib import Path

from av_driver.cache.memory import MAX_PIECE, MemoryCache
from av_driver.cache.store import Cache, Lease
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from av_driver.rules import admission


class ObjectService:
    """`scope` is the caller's right to read: whoever builds the service has resolved a commit with that caller's own
    credential and found the object in it. Nobody else's cached bytes are served without that."""

    def __init__(self, cache: Cache, engine: Engine, scope: str, memory: MemoryCache | None = None) -> None:
        if engine.dest_dir != cache.partial_dir():
            raise DriverError("validation", "the engine must download into the cache's partial folder")
        self.cache, self.engine, self.scope, self.memory = cache, engine, scope, memory
        self.hits = self.misses = 0  # for metrics; a lost count under load would not matter

    def get(self, digest: str, size: int, cls: int = admission.FOREGROUND, timeout: float | None = None) -> Lease:
        """A lease on the verified object: from the cache when this scope may read it, otherwise downloaded first (the download
        with this scope's own credential is what proves its right). `know` skips the download for bytes another scope cached."""
        lease = self.cache.open(self.scope, digest)
        if lease is not None:
            self.hits += 1
            return lease
        self.misses += 1
        path = self.engine.submit(digest, size, cls).result(timeout)
        self.cache.adopt(path, digest, self.scope, move=True)
        lease = self.cache.open(self.scope, digest)
        if lease is None:
            raise DriverError("integrity_failed", f"object {digest[:12]} could not be read back from the cache")
        return lease

    def read(self, digest: str, size: int, offset: int, length: int) -> bytes:
        """`length` bytes of the object from `offset`, cut at its end. Small pieces are kept in memory after the first read."""
        offset = max(0, offset)
        if self.memory is not None:
            cached = self.memory.get(digest)
            if cached is not None and self.cache.may_read(self.scope, digest):
                return cached[offset:offset + max(0, length)]
        with self.get(digest, size) as lease:
            if self.memory is not None and size <= MAX_PIECE:
                data = lease.path.read_bytes()
                self.memory.put(digest, data)
                return data[offset:offset + max(0, length)]
            with open(lease.path, "rb") as handle:
                handle.seek(offset)
                return handle.read(max(0, length))

    def warm(self, pieces: Mapping[str, int], cls: int = admission.WARM) -> list[Future[str]]:
        """Starts downloads without waiting; each completed one is adopted into the cache by its callback."""
        futures: list[Future[str]] = []
        for digest, size in pieces.items():
            if self.cache.may_read(self.scope, digest):
                continue
            inner = self.engine.submit(digest, size, cls)
            outer: Future[str] = Future()

            def done(f: Future[Path], digest: str = digest, outer: Future[str] = outer) -> None:
                try:
                    self.cache.adopt(f.result(), digest, self.scope, move=True)
                    outer.set_result(digest)
                except BaseException as exc:
                    outer.set_exception(exc)

            inner.add_done_callback(done)
            futures.append(outer)
        return futures

    def know(self, digest: str) -> bool:
        """The caller found `digest` in a commit this scope resolved: if the bytes are already cached, grant the read without
        downloading again. False when they are not cached."""
        if not self.cache.path_of(digest).is_file():
            return False
        self.cache.grant(self.scope, digest)
        return True

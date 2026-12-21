"""An object source that fails on demand: for every I/O test that must show what a bad network does."""
from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator

from av_sdk.storage import Capabilities, CancelToken, ObjectSource, StorageError


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FaultySource(ObjectSource):
    def __init__(self, *, ranges: bool = True, block: int = 1000) -> None:
        self.objects: dict[str, bytes] = {}
        self.ranges, self.block = ranges, block
        self.script: dict[str, list] = {}  # digest -> actions consumed one per read: "ok", "bad", ("fail", reason), ("cut", n, reason)
        self.reads: list[tuple[str, int]] = []
        self.gate: dict[str, threading.Event] = {}
        self.entered: dict[str, threading.Event] = {}
        self.active = 0
        self.max_active = 0
        self.started: list[str] = []
        self._lock = threading.Lock()

    def add(self, data: bytes) -> str:
        digest = digest_of(data)
        self.objects[digest] = data
        return digest

    def hold(self, digest: str) -> threading.Event:
        self.gate[digest] = threading.Event()
        self.entered[digest] = threading.Event()
        return self.gate[digest]

    def capabilities(self) -> Capabilities:
        return Capabilities(range_reads=self.ranges, batch_download=False, resume=True, compressed_objects=False, local=False)

    def has(self, digest: str) -> bool:
        return digest in self.objects

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        with self._lock:
            self.reads.append((digest, start))
            self.started.append(digest)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if digest in self.entered:
                self.entered[digest].set()
                while not self.gate[digest].wait(0.01):
                    if cancel is not None:
                        cancel.check()
            action = (self.script.get(digest) or ["ok"]).pop(0) if self.script.get(digest) else "ok"
            if isinstance(action, tuple) and action[0] == "fail":
                raise StorageError("validation", "scripted failure", action[1])
            data = self.objects[digest]
            if action == "bad":
                data = bytes(b ^ 1 for b in data[:1]) + data[1:]
            body = data[start:end]
            cut = action[1] if isinstance(action, tuple) and action[0] == "cut" else None
            sent = 0
            for offset in range(0, len(body), self.block):
                if cancel is not None:
                    cancel.check()
                chunk = body[offset:offset + self.block]
                if cut is not None and sent + len(chunk) > cut:
                    yield chunk[:cut - sent]
                    raise StorageError("validation", "connection reset", action[2])
                sent += len(chunk)
                yield chunk
        finally:
            with self._lock:
                self.active -= 1

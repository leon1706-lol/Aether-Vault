"""A byte-bounded in-memory cache for small pieces. Larger data relies on the operating system's page cache."""
from __future__ import annotations

import threading
from collections import OrderedDict

MAX_PIECE = 1 << 20


class MemoryCache:
    def __init__(self, budget_bytes: int) -> None:
        self.budget = budget_bytes
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, digest: str) -> bytes | None:
        with self._lock:
            data = self._items.get(digest)
            if data is None:
                self.misses += 1
                return None
            self._items.move_to_end(digest)
            self.hits += 1
            return data

    def put(self, digest: str, data: bytes) -> bool:
        """Keeps `data` if it is small enough to be worth it; drops the least recently used pieces to make room."""
        if len(data) > MAX_PIECE or len(data) > self.budget:
            return False
        with self._lock:
            old = self._items.pop(digest, None)
            if old is not None:
                self._bytes -= len(old)
            while self._items and self._bytes + len(data) > self.budget:
                _, dropped = self._items.popitem(last=False)
                self._bytes -= len(dropped)
            self._items[digest] = data
            self._bytes += len(data)
            return True

    def drop(self, digest: str) -> None:
        with self._lock:
            data = self._items.pop(digest, None)
            if data is not None:
                self._bytes -= len(data)

    def clear(self) -> None:
        """Gives all of it back, as quiet mode and switching off do."""
        with self._lock:
            self._items.clear()
            self._bytes = 0

    @property
    def used(self) -> int:
        return self._bytes

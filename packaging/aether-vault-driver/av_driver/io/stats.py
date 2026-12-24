"""Counters of the transfer engine, safe to read from any thread."""
from __future__ import annotations

import threading
from typing import Any


class Stats:
    FIELDS = ("submitted", "joined", "started", "finished", "failed", "cancelled", "retries", "bytes", "resumed_bytes",
              "integrity_failures", "seconds")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, float] = dict.fromkeys(self.FIELDS, 0)

    def add(self, name: str, amount: float = 1) -> None:
        with self._lock:
            self._values[name] += amount

    def snapshot(self, **extra: Any) -> dict[str, Any]:
        with self._lock:
            return {**self._values, **extra}

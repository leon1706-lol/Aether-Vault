"""Blocks a transfer until the token bucket of `rules.bandwidth` grants its bytes."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from av_driver.rules import bandwidth


class Limiter:
    """A shared rate limit. `bytes_per_second` of 0 or None means unlimited. Time moves in whole milliseconds. `total` is a
    limit shared with other transfers that the same bytes have to pass as well."""

    def __init__(self, bytes_per_second: int | None, burst: int | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 total: Limiter | None = None) -> None:
        self.total = total
        self.rate = max(1, bytes_per_second // 1000) if bytes_per_second else 0
        self.burst = burst or max(self.rate * 1000, 1 << 16)
        self._tokens = self.burst
        self._clock, self._sleep = clock, sleep
        self._last = int(clock() * 1000)
        self._lock = threading.Lock()

    def acquire(self, size: int, cancel: Callable[[], bool] | None = None) -> bool:
        """Waits until `size` bytes may be sent, in pieces no larger than the burst. False when `cancel()` turned true."""
        if self.total is not None and not self.total.acquire(size, cancel):
            return False
        if not self.rate:
            return True
        left = size
        while left > 0:
            want = min(left, self.burst)
            with self._lock:
                now = int(self._clock() * 1000)
                self._tokens, _ = bandwidth.step(self.burst, self.rate, self._tokens, ("tick", max(0, now - self._last)))
                self._last = max(self._last, now)
                self._tokens, got = bandwidth.step(self.burst, self.rate, self._tokens, ("take", want))
            if got:
                left -= got
                continue
            if cancel is not None and cancel():
                return False
            self._sleep(max(0.001, min(0.25, (want - self._tokens) / (self.rate * 1000))))
        return True


_totals: dict[int, Limiter] = {}
_totals_lock = threading.Lock()


def total(mbps: float | None) -> Limiter | None:
    """The one limiter of this process for the configured `bandwidth_mbps`, so that all mounts together stay under it."""
    if not mbps:
        return None
    rate = int(mbps * 125_000)
    with _totals_lock:
        return _totals.setdefault(rate, Limiter(rate))

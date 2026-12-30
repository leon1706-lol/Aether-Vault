"""Arms the compiled read path (`av_driver._core`) with verified pieces and takes back what it served.

A read reaches Python only when the compiled side cannot answer it. Python then fetches and checks as before, and arms the
pieces the read touched. Every armed piece holds a cache lease, so it is not evicted while a program has the file open."""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from av_driver.core import nativecore
from av_driver.rules import fastpath as rule

if TYPE_CHECKING:
    from av_driver.fs.host import MountHost

MOST_PIECES = 512  # armed per open file; further pieces are answered by Python
AHEAD = 32 << 20  # bytes past a read whose cached pieces are armed with it, so a reader in order stays compiled


def native() -> Any | None:
    """The compiled module, or None where it was not built, the Python core is chosen or `AV_DRIVER_FASTREAD=off`."""
    if os.environ.get("AV_DRIVER_FASTREAD", "").strip().lower() == "off":
        return None
    return nativecore.core()


@dataclass
class Armed:
    handle: int
    since: float
    leases: dict[int, Any] = field(default_factory=dict)  # piece start -> cache lease
    sizes: dict[int, int] = field(default_factory=dict)  # piece start -> length
    counted: set[int] = field(default_factory=set)  # pieces already among the cache's hits or misses


def touched(sizes: dict[int, int], offset: int, length: int) -> list[int]:
    """The starts of the pieces that hold a byte of the range."""
    return [start for start, size in sizes.items() if start < offset + length and offset < start + size]


class FastPath:
    """The armed files of one mount. `context` is the adapter's number of an open file, `handle` the host's."""

    def __init__(self, host: MountHost, module: Any, fallback: int = 0, clock: Callable[[], float] = time.monotonic) -> None:
        self.host, self.module, self.clock = host, module, clock
        self.mount = module.mount(fallback)
        self._armed: dict[int, Armed] = {}
        self._lock = threading.Lock()
        self._stopped = False

    def before(self, context: int) -> None:
        """Called when Python has to answer: takes over what was read since, and ends an arming that is too old."""
        with self._lock:
            armed = self._armed.get(context)
            if armed is not None:
                self._settle(context, rule.expired(self.clock() - armed.since))

    def after(self, context: int, handle: int, offset: int, length: int) -> None:
        """Arms the verified pieces the read touched, and the cached ones after them."""
        with self._lock:
            entry = None if self._stopped else self.host.fast_entry(handle)
            if entry is None:
                return
            armed = self._armed.get(context)
            have = armed.leases if armed else {}
            for start, size, lease in self.host.fast_pieces(entry, offset, length + AHEAD, have, MOST_PIECES - len(have)):
                if self.module.arm(self.mount, context, entry.size, start, size, str(lease.path), rule.SECONDS):
                    if armed is None:
                        armed = self._armed[context] = Armed(handle, self.clock())
                    armed.leases[start], armed.sizes[start] = lease, size
                else:
                    lease.close()
            armed = self._armed.get(context)
            if armed is not None:
                armed.counted.update(touched(armed.sizes, offset, length))  # Python answered this read and counted it

    def drop(self, context: int) -> None:
        with self._lock:
            if context in self._armed:
                self._settle(context, True)

    def stop(self) -> None:
        """Ends every arming and allows no new one; returns when no compiled read runs any more."""
        with self._lock:
            self._stopped = True
            for context in list(self._armed):
                self._settle(context, True)

    def close(self) -> None:
        self.stop()
        self.module.unmount(self.mount)

    def _settle(self, context: int, drop: bool) -> None:
        armed = self._armed[context]
        ranges, _served, _reads = self.module.drain(self.mount, context, drop)
        if ranges:
            self.host.fast_account(armed.handle, ranges)
            first = {start for offset, length in ranges for start in touched(armed.sizes, offset, length)} - armed.counted
            self.host.service.hits += len(first)  # a piece read ahead of Python is a hit like any other
            armed.counted |= first
        if drop:
            del self._armed[context]
            for lease in armed.leases.values():
                lease.close()

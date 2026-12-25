"""Which processors the transfer threads stay on, from `rules/cpuplan`; on only with `cpu.affinity`."""
from __future__ import annotations

import ctypes
import os
import sys
import threading

from av_driver.compute.topology import Topology, detect
from av_driver.rules import admission, cpuplan
from av_sdk import storage

LOW_MEMORY_MB = 1024


def low_memory(available_mb: float | None) -> bool:
    return available_mb is not None and available_mb < LOW_MEMORY_MB


def decoders(limits: dict[str, object]) -> int:
    """Objects unpacked at once: half the checking threads of `rules/cpuplan`."""
    layout = detect()
    return cpuplan.workers(len(layout.allowed), layout.quota, int(str(limits.get("workers", 8))),
                           False, low_memory(storage.available_memory_mb()))[1]


def pin_thread(cpus: list[int]) -> bool:
    """Keeps the calling thread on `cpus`. False where the system does not allow or offer that."""
    try:
        if sys.platform == "win32":  # pragma: no cover - the Windows call; the Driver tests cover it on Windows
            kernel = ctypes.WinDLL("kernel32")
            kernel.GetCurrentThread.restype = ctypes.c_void_p
            kernel.SetThreadAffinityMask.argtypes, kernel.SetThreadAffinityMask.restype = [ctypes.c_void_p, ctypes.c_size_t], ctypes.c_size_t
            mask = sum(1 << cpu for cpu in cpus if cpu < 64)
            return bool(mask) and bool(kernel.SetThreadAffinityMask(kernel.GetCurrentThread(), mask))
        setaffinity = getattr(os, "sched_setaffinity", None)
        if setaffinity is None or not cpus:
            return False
        setaffinity(0, set(cpus))
        return True
    except OSError:
        return False


class Placement:
    """Called by a transfer thread before each job: one group sharing a cache, the small cores for background work."""

    def __init__(self, topology: Topology) -> None:
        cpus = cpuplan.affinity(topology.groups, topology.big, topology.allowed, True)  # the large cache is left to the user's programs
        if topology.efficiency:  # a group of small cores alone would leave nothing for waiting reads
            cpus = list(topology.allowed)
        self.sets = {background: cpuplan.classed(cpus, topology.efficiency, background) for background in (False, True)}
        self._last = threading.local()

    def __call__(self, cls: int) -> None:
        background = cls >= admission.READAHEAD
        if getattr(self._last, "background", None) != background:
            self._last.background = background
            pin_thread(self.sets[background])

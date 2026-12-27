"""With several graphics cards, the threads that read for one run on the processor cores next to it (Linux, from sysfs).
Elsewhere, and on a machine with one memory node, nothing is pinned."""
from __future__ import annotations

import os
from pathlib import Path

SYSFS = Path("/sys/bus/pci/devices")


def parse_cpus(text: str) -> set[int]:
    """"0-3,8" -> {0, 1, 2, 3, 8}."""
    out: set[int] = set()
    for part in filter(None, text.strip().split(",")):
        first, _, last = part.partition("-")
        out.update(range(int(first), int(last or first) + 1))
    return out


def cpus_near(pci_bus: str) -> set[int]:
    if not pci_bus:
        return set()
    try:
        device = SYSFS / pci_bus
        if int((device / "numa_node").read_text()) < 0:
            return set()
        return parse_cpus((device / "local_cpulist").read_text())
    except (OSError, ValueError):
        return set()


def near(pci_bus: str) -> None:
    """Pins the calling thread, only to cores it may already use."""
    wanted = cpus_near(pci_bus)
    get, put = getattr(os, "sched_getaffinity", None), getattr(os, "sched_setaffinity", None)
    if not wanted or get is None or put is None:
        return
    allowed = wanted & get(0)
    if allowed:
        put(0, allowed)

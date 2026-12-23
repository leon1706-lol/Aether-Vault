"""Separate worker pools for hashing, decompression and disk reads, sized by `rules/cpuplan` and shrunk when the machine is
busy or short of memory."""
from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from av_driver.compute.topology import Topology
from av_driver.rules import cpuplan
from av_sdk import storage

LOW_MEMORY_MB = 1024
KINDS = ("hash", "decode", "disk")


def low_memory(available_mb: float | None) -> bool:
    return available_mb is not None and available_mb < LOW_MEMORY_MB


class Pools:
    def __init__(self, topology: Topology, limit: int, *, busy: bool = False, pin: bool = False,
                 memory: Callable[[], float | None] = storage.available_memory_mb) -> None:
        self.topology, self.limit, self.pin, self.memory = topology, limit, pin, memory
        self.sizes: dict[str, int] = {}
        self._pools: dict[str, ThreadPoolExecutor] = {}
        self.resize(busy)

    def resize(self, busy: bool) -> None:
        plan = cpuplan.workers(len(self.topology.allowed), self.topology.quota, self.limit, busy, low_memory(self.memory()))
        sizes = dict(zip(KINDS, plan))
        cpus = cpuplan.affinity(self.topology.groups, self.topology.big, self.topology.allowed, busy)
        for kind, size in sizes.items():
            if self.sizes.get(kind) != size:
                old = self._pools.get(kind)
                self._pools[kind] = ThreadPoolExecutor(size, thread_name_prefix=f"av-{kind}", initializer=self._place,
                                                       initargs=(cpus,) if self.pin else (None,))
                if old is not None:
                    old.shutdown(wait=False)  # what it already holds still runs
        self.sizes = sizes

    @staticmethod
    def _place(cpus: Any) -> None:
        affinity = getattr(os, "sched_setaffinity", None)
        if cpus and affinity is not None:
            try:
                affinity(0, set(cpus))
            except OSError:
                pass

    def submit(self, kind: str, function: Callable[..., Any], *args: Any) -> Future[Any]:
        return self._pools[kind].submit(function, *args)

    def shutdown(self) -> None:
        for pool in self._pools.values():
            pool.shutdown(wait=True)

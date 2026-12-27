"""How many workers to start and which processors to use (Lean model: `DriverCpuPlan`)."""
from __future__ import annotations

from collections.abc import Sequence


def workers(allowed: int, quota: int, limit: int, busy: bool, low_memory: bool) -> tuple[int, int, int]:
    """(hashing, decoding, disk) workers. `allowed` processors, a container `quota` (0 = none) and the user's `limit` bound them;
    a busy machine or little memory halves them; each is at least 1."""
    base = max(1, min(allowed if quota <= 0 else min(allowed, quota), limit))
    if busy or low_memory:
        base = max(1, base // 2)
    return base, max(1, base // 2), min(base, 4)


def affinity(groups: Sequence[Sequence[int]], big: int, allowed: Sequence[int], user_on_big: bool) -> list[int]:
    """The processors one transfer's threads stay on: the largest group sharing a cache, among the allowed ones. While the
    user's own program runs on the group with the large cache (`big`, -1 = none), that group is left to it."""
    usable = [(index, [cpu for cpu in group if cpu in allowed]) for index, group in enumerate(groups)]
    usable = [(index, cpus) for index, cpus in usable if cpus]
    if user_on_big and len(usable) > 1:
        usable = [(index, cpus) for index, cpus in usable if index != big]
    if not usable:
        return list(allowed)
    return max(usable, key=lambda item: len(item[1]))[1]


def classed(cpus: Sequence[int], efficiency: Sequence[int], background: bool) -> list[int]:
    """Of `cpus`: background work goes to efficiency cores, waiting reads to the others; all of them where there is no such kind."""
    wanted = [cpu for cpu in cpus if (cpu in efficiency) == background]
    return wanted or list(cpus)

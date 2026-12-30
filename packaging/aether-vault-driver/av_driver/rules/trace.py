"""One step of each whole-system model, for replaying what the running Driver recorded (Lean models: `DriverConcurrent`,
`DriverProgress`, `DriverCrash`)."""
from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import Any

from av_driver.rules import admission, hydration

Slot = tuple[hydration.State, int]
Repo = tuple[list[Any], list[Any], list[Any], list[Any]]  # objects, tip, checked, part files
EMPTY_SLOT: Slot = (hydration.INIT, 0)


def slot_step(key: Hashable, slot: Slot, mounted: bool, name: str, event: tuple[Any, ...] = ()) -> Slot:
    """One piece and its running reads. A download event is taken only while no read holds the piece; a read starts only
    on a mounted, verified piece."""
    serve, leases = slot
    if name == "net":
        return (hydration.step(key, serve, event), 0) if leases == 0 else slot
    if name == "acquire":
        return (serve, leases + 1) if mounted and hydration.can_serve(serve) else slot
    if name == "release":
        return (serve, max(0, leases - 1))
    return slot


def progress_step(workers: int, limit: int, waiting: Sequence[int], running: Sequence[int], name: str,
                  index: int) -> tuple[list[int], list[int]] | None:
    """(waiting, running) after starting `waiting[index]` or finishing `running[index]`; None when that is no step."""
    if name == "start" and 0 <= index < len(waiting):
        size = waiting[index]
        if admission.admit(workers, limit, len(running), sum(running), size):
            return [*waiting[:index], *waiting[index + 1:]], [size, *running]
    if name == "finish" and 0 <= index < len(running):
        return list(waiting), [*running[:index], *running[index + 1:]]
    return None


def crash_step(repo: Repo, name: str, value: Any) -> Repo:
    """The commit writer and the cache, one step: the branch moves only when everything it needs is stored, and nothing is
    checked that was not downloaded."""
    objects, tip, checked, parts = repo
    if name == "put":
        return ([value, *objects], tip, checked, parts)
    if name == "move":
        stored = set(objects)
        return (objects, list(value), checked, parts) if all(o in stored for o in value) else repo
    if name == "download":
        return (objects, tip, checked, [value, *parts])
    if name == "verify" and value in parts:
        left = list(parts)
        left.remove(value)
        return (objects, tip, [value, *checked], left)
    return repo

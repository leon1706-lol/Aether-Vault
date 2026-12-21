"""A mount's pinned commit and its unmount protocol (Lean models: `DriverPinned`, `DriverUnmount`)."""
from __future__ import annotations

MOVE, PUSH, FAIL, REMOUNT = 0, 1, 2, 3
ACTIVE, DRAINING, UNMOUNTED = 0, 1, 2


def step(commit: int, event: tuple[int, int]) -> int:
    """The commit a mount shows after an event. Only a remount changes it; branch moves, pushes and failures do not."""
    kind, arg = event
    return arg if kind == REMOUNT else commit


def run(commit: int, events: list[tuple[int, int]]) -> int:
    for event in events:
        commit = step(commit, event)
    return commit


def may_start_read(state: int) -> bool:
    return state == ACTIVE


def begin_unmount(state: int, dirty: bool, discard: bool) -> int:
    """Active becomes draining, unless the overlay holds changes nobody chose to drop."""
    if state == ACTIVE and (not dirty or discard):
        return DRAINING
    return state


def finish_unmount(state: int, running_reads: int, deadline_passed: bool) -> tuple[int, int]:
    """(state, reads still running): draining ends when no read runs; after the deadline the running ones are failed."""
    if state != DRAINING:
        return state, running_reads
    if running_reads == 0 or deadline_passed:
        return UNMOUNTED, 0
    return state, running_reads

"""Self-repair (Lean model: `DriverRepair`): data is replaced only by data with the right hash, the damaged bytes are set
aside instead of deleted, and a background pass runs at most once a week on a PC that is idle and on mains power."""
from __future__ import annotations

from collections.abc import Iterable

EVERY = 7 * 86400


def due(now: int, last_pass: int, enabled: bool, on_mains: bool, busy: bool) -> bool:
    return enabled and on_mains and not busy and now - last_pass >= EVERY


def first_sound(candidates_sound: Iterable[bool]) -> int:
    """The index of the first copy whose bytes match the hash, or -1. Stops at the first one, so later copies are not fetched."""
    for index, sound in enumerate(candidates_sound):
        if sound:
            return index
    return -1


def verdict(current_sound: bool, found: int) -> str:
    if current_sound:
        return "keep"
    return "repaired" if found >= 0 else "lost"

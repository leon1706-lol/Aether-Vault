"""Quiet mode, decided (Lean model: `DriverQuiet`): when Aether-Vault keeps out of the way of a game, a presentation, a
battery or a full memory. Quiet only ever lowers limits; it starts nothing and drops no data."""
from __future__ import annotations

AUTO, ON, OFF = "auto", "on", "off"
HOLD = 60  # seconds quiet stays after the last trigger


def effective(mode: str, until: int, now: int) -> str:
    """A timed `on` that has run out is `auto` again."""
    return AUTO if mode == ON and until and now >= until else mode


def seen(triggered: bool, now: int, last: int) -> int:
    """When something last asked for quiet (0 = never)."""
    return now if triggered else last


def quiet(mode: str, until: int, now: int, triggered: bool, last: int) -> bool:
    mode = effective(mode, until, now)
    if mode == OFF:
        return False
    if mode == ON:
        return True
    return triggered or (last > 0 and now - last < HOLD)


def limits(quiet_now: bool, prefetch: int, memory: int, idle_after: int, mounts: int) -> tuple[int, int, int]:
    """(read-ahead budget, memory cache, seconds an unused runtime stays)."""
    if not quiet_now:
        return prefetch, memory, idle_after
    return 0, 0, 0 if mounts == 0 else idle_after

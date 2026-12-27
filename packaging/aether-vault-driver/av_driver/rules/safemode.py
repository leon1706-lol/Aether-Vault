"""Watching the runtime and safe mode (Lean model: `DriverSafeMode`): three crashes in ten minutes start safe mode, which
allows reading only; nothing but the user leaves it."""
from __future__ import annotations

WINDOW = 600
LIMIT = 3
STALE_CHECKS = 8
OPTIONAL = ("write", "gpu", "kernel", "peer", "fabric", "learning", "writeback")

State = tuple[bool, tuple[int, ...]]  # (safe mode, times of recent crashes in seconds)
CLEAR: State = (False, ())


def crash(state: State, now: int) -> State:
    safe, crashes = state
    recent = (*(t for t in crashes if now - t < WINDOW), now)
    return safe or len(recent) >= LIMIT, recent


def leave(state: State) -> State:
    """The user's own decision; the earlier crashes are forgotten."""
    return CLEAR


def allowed(part: str, safe: bool) -> bool:
    return not safe or part not in OPTIONAL


def watch(alive: bool, unchanged_checks: int, mounts: int) -> str:
    """What the watchdog does: `release` a dead or hung runtime's mounts, `end` itself when nothing is mounted, else `wait`.
    Unchanged heartbeats are counted, not measured in seconds, so a PC that slept is not mistaken for a hang."""
    if mounts == 0:
        return "end"
    if not alive or unchanged_checks >= STALE_CHECKS:
        return "release"
    return "wait"

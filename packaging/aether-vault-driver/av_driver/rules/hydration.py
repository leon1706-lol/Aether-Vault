"""One piece of a mounted file: bytes are served only after they were checked (Lean model: `DriverServe`)."""
from __future__ import annotations

from typing import Any, Hashable, Optional, Tuple

MISSING, FETCHING, CHECKING, READY, FAILED = "missing", "fetching", "checking", "ready", "failed"
State = Tuple[str, Optional[Hashable]]
INIT: State = (MISSING, None)


def step(key: Hashable, state: State, event: tuple[Any, ...]) -> State:
    """The state after one event: ("fetch",), ("arrive", digest), ("check",), ("evict",), ("fail",) or ("retry",).
    An event that makes no sense in the current phase leaves the state alone. Only a check that finds the buffered
    digest equal to `key` leads to ready."""
    phase, content = state
    name = event[0]
    if name == "fetch" and phase == MISSING:
        return (FETCHING, None)
    if name == "arrive" and phase == FETCHING:
        return (CHECKING, event[1])
    if name == "check" and phase == CHECKING:
        return (READY, content) if content == key else (FAILED, None)
    if name == "evict" and phase == READY:
        return (MISSING, None)
    if name == "fail" and phase in (FETCHING, CHECKING):
        return (FAILED, None)
    if name == "retry" and phase == FAILED:
        return (MISSING, None)
    return state


def run(key: Hashable, events: list[tuple[Any, ...]], state: State = INIT) -> State:
    for event in events:
        state = step(key, state, event)
    return state


def can_serve(state: State) -> bool:
    """Reads are served from ready only."""
    return state[0] == READY

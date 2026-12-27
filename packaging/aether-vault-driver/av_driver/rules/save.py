"""Saving a model from the card (Lean model: `DriverSave`): the values of one single moment are copied while the program
waits; writing and committing happen afterwards; "saved" is said only once the commit exists."""
from __future__ import annotations

IDLE, COPYING, WRITING, SAVED, FAILED = "idle", "copying", "writing", "saved", "failed"

# (phase, value the program holds now, value captured, value committed; 0 = nothing)
State = tuple[str, int, int, int]
NEW: State = (IDLE, 1, 0, 0)


def step(state: State, event: str) -> State:
    """Events: "write" (the program changes its weights), "save", "copied", "committed", "error". One that does not fit the
    phase changes nothing; a write during the copy is held back by the program's own wait."""
    phase, live, captured, stored = state
    if event == "write" and phase != COPYING:
        return phase, live + 1, captured, stored
    if event == "save" and phase in (IDLE, SAVED, FAILED):
        return COPYING, live, captured, stored
    if event == "copied" and phase == COPYING:
        return WRITING, live, live, stored
    if event == "committed" and phase == WRITING:
        return SAVED, live, captured, captured
    if event == "error" and phase in (COPYING, WRITING):
        return FAILED, live, captured, stored
    return state


def decide(busy: bool, policy: str) -> str:
    """The next save while one is still running: "wait" for it or "skip" this one, as the program chose."""
    if not busy:
        return "start"
    return "skip" if policy == "skip" else "wait"

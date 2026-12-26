"""Many readers of one piece share one transfer (Lean model: `DriverCoalesce`). State is (waiters, running)."""
from __future__ import annotations

State = tuple[int, bool]
INIT: State = (0, False)


def step(state: State, event: str) -> tuple[State, str]:
    """(new state, effect) after "join", "leave" or "finish". Effects: "start" a transfer, "cancel" it, "deliver" its result to
    all waiters, or "none". A transfer starts only for the first waiter and is cancelled only when the last one leaves."""
    waiters, running = state
    if event == "join":
        return (waiters + 1, True), ("none" if running else "start")
    if event == "leave" and waiters > 0:
        if waiters == 1:
            return (0, False), "cancel"
        return (waiters - 1, True), "none"
    if event == "finish" and running:
        return (0, False), "deliver"
    return state, "none"


def run(state: State, events: list[str]) -> tuple[State, list[str]]:
    effects: list[str] = []
    for event in events:
        state, effect = step(state, event)
        effects.append(effect)
    return state, effects

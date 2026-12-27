"""Installed, active, running, switched off (Lean model: `DriverLifecycle`)."""
from __future__ import annotations

from typing import Tuple

NOT_INSTALLED, INACTIVE, ACTIVE = "not_installed", "inactive", "active"
State = Tuple[str, bool, bool]  # phase, running, off
INIT: State = (NOT_INSTALLED, False, False)


def step(state: State, event: str) -> State:
    """One event. `start` takes effect only while active and not switched off; `disable`, `uninstall` and `switch_off`
    always stop the process; active is entered only by `enable`."""
    phase, running, off = state
    if event == "install":
        return (INACTIVE, running, off) if phase == NOT_INSTALLED else state
    if event == "enable":
        return (ACTIVE, running, off) if phase == INACTIVE else state
    if event == "disable":
        return (INACTIVE, False, off) if phase == ACTIVE else state
    if event == "uninstall":
        return (NOT_INSTALLED, False, off)
    if event == "start":
        return (phase, True, off) if phase == ACTIVE and not off else state
    if event in ("stop", "crash", "idle_exit"):
        return (phase, False, off)
    if event == "switch_off":
        return (phase, False, True)
    if event == "switch_on":
        return (phase, running, False)
    raise ValueError(f"unknown lifecycle event {event!r}")


def run(events: list[str], state: State = INIT) -> State:
    for event in events:
        state = step(state, event)
    return state


def may_start(state: State) -> bool:
    """The only gate that lets the runtime start."""
    return state[0] == ACTIVE and not state[2]

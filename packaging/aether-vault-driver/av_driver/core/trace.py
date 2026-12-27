"""Records what the cache did with each object (`AV_DRIVER_TRACE=FILE`) and checks such a record against the serving rule.

The check replays every event through `rules/hydration`, the function proven as `DriverServe`: a test run, a fault test or a
soak that served anything unverified shows up as a violation."""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable

from av_driver.rules import hydration

VARIABLE = "AV_DRIVER_TRACE"
#: Like fault points, only a source checkout listens.
_ARMED = "site-packages" not in __file__ and "dist-packages" not in __file__
_LOCK = threading.Lock()


def emit(event: str, digest: str, got: str = "") -> None:
    """`arrive` (bytes with digest `got` were checked), `trust` (kept without hashing), `serve` or `evict`."""
    path = os.environ.get(VARIABLE) if _ARMED else None
    if not path:
        return
    line = json.dumps({"e": event, "d": digest, "got": got}, separators=(",", ":"))
    with _LOCK, open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")


def check(lines: Iterable[str], allow_trust: bool = False) -> list[str]:
    """The violations of a record; empty when every serve was of a verified object."""
    states: dict[str, hydration.State] = {}
    wrong: list[str] = []
    for number, line in enumerate(lines, 1):
        record = json.loads(line)
        event, digest = record["e"], record["d"]
        state = states.get(digest, hydration.INIT)
        if event == "arrive":
            again = [("evict",)] if state[0] == hydration.READY else [("retry",)]
            state = hydration.run(digest, [*again, ("fetch",), ("arrive", record["got"]), ("check",)], state)
        elif event == "trust":
            if allow_trust:
                state = (hydration.READY, digest)
            elif not hydration.can_serve(state):
                wrong.append(f"line {number}: {digest[:12]} was kept without ever being hashed")
        elif event == "evict":
            state = hydration.step(digest, state, ("evict",))
        elif event == "serve" and not hydration.can_serve(state):
            wrong.append(f"line {number}: {digest[:12]} was served while {state[0]}")
        states[digest] = state
    return wrong

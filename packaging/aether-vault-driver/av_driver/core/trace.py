"""Records what the Driver did (`AV_DRIVER_TRACE=FILE`) and replays such a record against the proven models.

Serving is replayed through `rules/hydration` (`DriverServe`), reads against eviction through `DriverConcurrent`, the
transfer queue through `DriverProgress`, and downloads and commits through `DriverCrash`. A test run, a fault test or a
soak that did something no model allows shows up as a violation."""
from __future__ import annotations

import itertools
import json
import os
import threading
from collections.abc import Iterable
from typing import Any

from av_driver.rules import hydration
from av_driver.rules import trace as model

VARIABLE = "AV_DRIVER_TRACE"
#: Like fault points, only a source checkout listens.
_ARMED = "site-packages" not in __file__ and "dist-packages" not in __file__
_LOCK = threading.Lock()
_NAMES = itertools.count(1)


def name(kind: str) -> str:
    """A name no other cache or engine of any process in one record has."""
    return f"{kind}-{os.getpid()}-{next(_NAMES)}"


def active() -> bool:
    return bool(_ARMED and os.environ.get(VARIABLE))


def emit(event: str, digest: str, got: str = "", **more: Any) -> None:
    """Serving: `arrive` (bytes with digest `got` were checked), `trust` (kept without hashing), `serve`, `evict` or
    `damaged`. Reads: `acquire`, `release`. Queue: `wait`, `start`, `done`, `drop`. Writing: `download`, `verify`, `put`,
    `move`. `by` names the cache or engine the event belongs to."""
    path = os.environ.get(VARIABLE) if _ARMED else None
    if not path:
        return
    line = json.dumps({"e": event, "d": digest, "got": got, **more}, separators=(",", ":"))
    with _LOCK, open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")


def committed(objects: Any, snapshot: Any, changed: Iterable[str]) -> None:
    """A branch moved to `snapshot`: notes which objects of the changed files are stored, then the move."""
    if not active():
        return
    need = sorted({piece.digest for path in changed if path in snapshot.files for piece in snapshot.files[path].pieces})
    for digest in need:
        if objects.has(digest):
            emit("put", digest)
    emit("move", snapshot.commit, need=need)


class _Replay:
    def __init__(self, allow_trust: bool) -> None:
        self.allow_trust = allow_trust
        self.states: dict[tuple[str, str], hydration.State] = {}  # (cache, digest)
        self.hashed: set[str] = set()  # digests some cache has ever verified: a later start may trust its stamp
        self.leases: dict[tuple[str, str], int] = {}
        self.queues: dict[str, tuple[list[int], list[int]]] = {}
        self.repo: model.Repo = ([], [], [], [])
        self.wrong: list[str] = []

    def serving(self, number: int, event: str, digest: str, got: str, by: str) -> None:
        state = self.states.get((by, digest), hydration.INIT)
        if event == "arrive":
            again = [("evict",)] if state[0] == hydration.READY else [("retry",)]
            state = hydration.run(digest, [*again, ("fetch",), ("arrive", got), ("check",)], state)
        elif event == "trust":
            if self.allow_trust:
                state = (hydration.READY, digest)
            elif digest in self.hashed:
                state = (hydration.READY, digest)
            elif not hydration.can_serve(state):
                self.wrong.append(f"line {number}: {digest[:12]} was kept without ever being hashed")
        elif event in ("evict", "damaged"):
            state = hydration.step(digest, state, ("evict",))
        elif event == "serve" and not hydration.can_serve(state):
            self.wrong.append(f"line {number}: {digest[:12]} was served while {state[0]}")
        if hydration.can_serve(state):
            self.hashed.add(digest)
        self.states[(by, digest)] = state

    def reading(self, number: int, event: str, digest: str, by: str) -> None:
        held = (by, digest)
        leases = self.leases.get(held, 0)
        slot = (self.states.get(held, hydration.INIT), leases)
        if event == "acquire":
            after = model.slot_step(digest, slot, True, "acquire")
            if after[1] == leases:
                self.wrong.append(f"line {number}: a read of {digest[:12]} started while it was {slot[0][0]}")
            self.leases[held] = leases + 1
        elif event == "release":
            if not leases:
                self.wrong.append(f"line {number}: a read of {digest[:12]} ended that never started")
            self.leases[held] = model.slot_step(digest, slot, True, "release")[1]
        elif event == "evict" and leases and model.slot_step(digest, slot, True, "net", ("evict",)) == slot:
            self.wrong.append(f"line {number}: {digest[:12]} was dropped while {leases} read(s) used it")

    def queue(self, number: int, event: str, record: dict[str, Any]) -> None:
        waiting, running = self.queues.setdefault(str(record.get("by", "")), ([], []))
        size = int(record.get("size", 0))
        if event == "wait":
            waiting.append(size)
            return
        held = waiting if event in ("start", "drop") else running
        if size not in held:
            self.wrong.append(f"line {number}: a transfer of {size} bytes did `{event}` without being there")
        elif event == "start":
            after = model.progress_step(int(record["w"]), int(record["l"]), waiting, running, "start", waiting.index(size))
            if after is None:
                self.wrong.append(f"line {number}: a transfer of {size} bytes started although the limit was reached")
                waiting.remove(size)
                running.append(size)
            else:
                self.queues[str(record.get("by", ""))] = after
        else:
            held.remove(size)

    def writing(self, number: int, event: str, record: dict[str, Any]) -> None:
        digest = record["d"]
        if event in ("put", "download"):
            self.repo = model.crash_step(self.repo, event, digest)
            return
        after = model.crash_step(self.repo, event, record.get("need", []) if event == "move" else digest)
        if after is self.repo:
            what = "moved to a commit whose objects are not all stored" if event == "move" else "was published without a download"
            self.wrong.append(f"line {number}: {digest[:12]} {what}")
        self.repo = after


def check(lines: Iterable[str], allow_trust: bool = False, complete: bool = False) -> list[str]:
    """The violations of a record; empty when every step was one the models allow. `complete`: the run ended normally, so
    no transfer may be left waiting or running."""
    replay = _Replay(allow_trust)
    for number, line in enumerate(lines, 1):
        record = json.loads(line)
        event, digest = record["e"], record["d"]
        if event in ("acquire", "release", "evict"):
            replay.reading(number, event, digest, str(record.get("by", "")))
        if event in ("arrive", "trust", "evict", "damaged", "serve"):
            replay.serving(number, event, digest, record.get("got", ""), str(record.get("by", "")))
        elif event in ("wait", "start", "done", "drop"):
            replay.queue(number, event, record)
        elif event in ("download", "verify", "put", "move"):
            replay.writing(number, event, record)
    if complete:
        for by, (waiting, running) in replay.queues.items():
            if waiting or running:
                replay.wrong.append(f"{by}: {len(waiting)} transfer(s) still waiting and {len(running)} running at the end")
    return replay.wrong

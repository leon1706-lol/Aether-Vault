"""The overlay journal and recovery after a crash (Lean model: `DriverJournal`)."""
from __future__ import annotations

from collections.abc import Sequence

STEP, END = 0, 1
Record = tuple[int, int]


def recover(log: Sequence[Record]) -> list[int]:
    """The steps of every operation whose END record is in the log, in order. Steps after the last END (a torn tail) are dropped."""
    done: list[int] = []
    pending: list[int] = []
    for kind, arg in log:
        if kind == END:
            done += pending
            pending = []
        else:
            pending.append(arg)
    return done


def canon(log: Sequence[Record]) -> list[Record]:
    """The journal rewritten in its recovered form: each recovered step as one finished operation."""
    return [record for step in recover(log) for record in ((STEP, step), (END, 0))]

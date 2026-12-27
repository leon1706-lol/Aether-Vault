"""Which waiting transfer starts next, and whether it may start (Lean model: `DriverAdmission`)."""
from __future__ import annotations

FOREGROUND, WARM, READAHEAD, BACKGROUND = 0, 1, 2, 3


def admit(workers: int, inflight_limit: int, running: int, inflight: int, size: int) -> bool:
    """A transfer starts when a worker is free and its bytes fit under the in-flight limit. A piece larger than the limit
    still starts, but only alone, so nothing waits forever."""
    return running < workers and (inflight + size <= inflight_limit or running == 0)


def pick(classes: list[int]) -> int | None:
    """The index of the waiting transfer to start: the lowest class (foreground first), the oldest among equals."""
    best: int | None = None
    for index, cls in enumerate(classes):
        if best is None or cls < classes[best]:
            best = index
    return best

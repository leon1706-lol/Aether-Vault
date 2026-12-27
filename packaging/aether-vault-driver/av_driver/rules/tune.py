"""What tuning may choose (Lean model: `DriverTune`). Measurements are whole numbers, higher is better."""
from __future__ import annotations

from collections.abc import Sequence

SESSION = 1  # as in `verifylevel`


def choose(candidates: Sequence[tuple[bool, bool, int, int]]) -> int | None:
    """The index to use, from rows of (passed its self-test, usable on this machine, median, spread) listed simplest first. A
    later one wins only if it is at least 5% faster and faster beyond both spreads. None when no row may be used."""
    best: int | None = None
    for index, (passed, usable, median, spread) in enumerate(candidates):
        if not (passed and usable):
            continue
        if best is None:
            best = index
            continue
        _, _, held, held_spread = candidates[best]
        if median * 100 >= held * 105 and median - spread > held + held_spread:
            best = index
    return best


def clamp(wanted: int, user: int, company: int, machine: int) -> int:
    """A tuned limit: never above the user's, the company's (0 = none) or the machine's, never below 1."""
    limit = min(wanted, user, machine)
    if company > 0:
        limit = min(limit, company)
    return max(1, limit)


def verify_choice(wanted: int, user: int, company: int, opted_in: bool) -> int:
    """The repeat-check level tuning may set: never below the user's or the company's, and never below once per start unless the
    user opted in. First arrival is always verified, whatever this says (`verifylevel.must_verify`)."""
    return max(wanted, user, company, 0 if opted_in else SESSION)

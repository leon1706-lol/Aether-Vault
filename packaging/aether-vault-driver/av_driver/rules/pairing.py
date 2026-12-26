"""When a pairing code still works (Lean model: `DriverPairing`): once, and only before it expires."""
from __future__ import annotations


def usable(now: int, expires: int, used: bool) -> bool:
    return not used and now < expires

"""How strictly cached bytes are re-checked (Lean model: `DriverVerifyLevel`). Levels: 0 stamp (trust size and date), 1 session (once per
start), 2 always. The level in force is the strictest of the user's, the company's and the mount's, and data that has just arrived is
always checked whatever the level."""
from __future__ import annotations

STAMP, SESSION, ALWAYS = 0, 1, 2


def effective(user: int, company: int, mount: int) -> int:
    return max(user, company, mount)


def must_verify(level: int, first_arrival: bool, checked_this_session: bool, stamp_unchanged: bool) -> bool:
    if first_arrival or level >= ALWAYS or not stamp_unchanged:
        return True
    return level == SESSION and not checked_this_session

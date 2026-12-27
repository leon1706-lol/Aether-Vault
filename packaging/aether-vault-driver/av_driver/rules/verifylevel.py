"""How strictly cached bytes are re-checked (Lean model: `DriverVerifyLevel`). Levels: 0 stamp (trust size and date), 1 session (once per
start), 2 always. The level in force is the strictest of the user's, the company's and the mount's, and data that has just arrived is
always checked whatever the level. A file the kernel itself keeps unchanged (fs-verity, and its measurement still the one taken
when it was checked) needs no repeat check, unless the level asks for every time."""
from __future__ import annotations

STAMP, SESSION, ALWAYS = 0, 1, 2


def effective(user: int, company: int, mount: int) -> int:
    return max(user, company, mount)


def must_verify(level: int, first_arrival: bool, checked_this_session: bool, stamp_unchanged: bool, sealed: bool = False) -> bool:
    if first_arrival or level >= ALWAYS:
        return True
    if sealed:
        return False
    if not stamp_unchanged:
        return True
    return level == SESSION and not checked_this_session

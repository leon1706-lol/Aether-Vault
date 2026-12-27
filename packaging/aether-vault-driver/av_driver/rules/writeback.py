"""When written files become a commit, what happens when the registry's branch moved, and how much may wait to be sent.
Modelled in `formal/AetherVaultFormal/DriverWriteback.lean`."""
from __future__ import annotations

from collections.abc import Sequence

FAST, MERGE, CONFLICT = 0, 1, 2
LOCAL, COMMITTED, UPLOADED = 0, 1, 2
WRITE, COMMIT, SENT = 0, 1, 2


def decide(moved: bool, ours: Sequence[str], theirs: Sequence[str]) -> int:
    """Nobody else moved the branch: FAST. Others changed other files: MERGE. The same file: CONFLICT."""
    if not moved:
        return FAST
    return CONFLICT if set(ours) & set(theirs) else MERGE


def due(quiet_seconds: int, settle: int, pending_bytes: int, group_bytes: int) -> bool:
    """A group is committed after a pause in writing, or as soon as it is large."""
    return pending_bytes >= group_bytes or quiet_seconds >= settle


def may_write(unsent: int, incoming: int, limit: int) -> bool:
    """Writing waits while too much is unsent. With nothing unsent, one write of any size goes through."""
    return unsent == 0 or unsent + incoming <= limit


def advance(state: int, event: int) -> int:
    """Where a file's newest content is. A write makes it local again; only committed content can be sent."""
    if event == WRITE:
        return LOCAL
    if event == COMMIT and state == LOCAL:
        return COMMITTED
    if event == SENT and state == COMMITTED:
        return UPLOADED
    return state

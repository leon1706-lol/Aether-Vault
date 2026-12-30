"""Who may run and approve an organisation migration job, and when. Pure: times are numbers given by the caller."""
from __future__ import annotations

TAKE, RENEW, REFUSE = "take", "renew", "refuse"


def lease(holder: str | None, expires: int, worker: str, now: int) -> str:
    """A job has at most one live holder: another worker gets it only after the lease has run out."""
    if holder is None or expires <= now:
        return TAKE
    return RENEW if holder == worker else REFUSE


def may_approve(has_review: bool, requester: str, approver: str, four_eyes: bool) -> bool:
    return has_review and not (four_eyes and requester == approver)


def approval_holds(approved_hash: str | None, plan_hash: str) -> bool:
    """An approval is for one plan: a changed plan has none."""
    return approved_hash is not None and approved_hash == plan_hash


def window_open(start: int | None, end: int | None, minute: int) -> bool:
    """`start` and `end` are minutes of the day, UTC; a window may run over midnight. Without both it is always open."""
    if start is None or end is None:
        return True
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end


ROLE_BY_LEVEL = (None, "reader", "trainer", "maintainer", "admin")  # never owner
VERIFY_LEVELS = ("none", "sample", "full")


def suggest_role(level: int, grantable: set[int]) -> str | None:
    """The role for an old access level (1 read, 2 write, 3 maintain, 4 admin), stepped down until the admin who
    applies it may grant it. Never more than before; None when nothing may be granted."""
    for candidate in range(min(level, len(ROLE_BY_LEVEL) - 1), 0, -1):
        if candidate in grantable:
            return ROLE_BY_LEVEL[candidate]
    return None


def turn_key(served: int, created: int, size: int, now: int, overdue_after: int) -> tuple[int, int, int, int]:
    """Sort key of a waiting job: the project that had a turn longest ago first; inside it small jobs first, but a
    job that waited too long is only preceded by older ones."""
    if now - created >= overdue_after:
        return served, 0, created, size
    return served, 1, size, created


def region_allowed(allowed: list[str] | None, region: str | None) -> bool:
    return allowed is None or (region is not None and region in allowed)


def verify_meets(required: int | None, actual: int | None) -> bool:
    return required is None or (actual is not None and required <= actual)


def within(limit: int | None, value: int | None) -> bool:
    return limit is None or (value is not None and value <= limit)

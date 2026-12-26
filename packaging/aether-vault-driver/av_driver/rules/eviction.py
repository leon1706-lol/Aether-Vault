"""Which cache entries to drop to get back under budget (Lean model: `DriverEvict`)."""
from __future__ import annotations


def plan(entries: list[tuple[int, bool]], target: int) -> list[int]:
    """`entries` are (size, protected) in the order the policy would drop them. Returns the indexes to drop: walking the order,
    a protected entry (pinned, open, protected for a job) is skipped, anything else is dropped, and the walk ends the moment
    the total is at or under `target`. Nothing is dropped when the cache already fits."""
    total = sum(size for size, _ in entries)
    dropped: list[int] = []
    for index, (size, protected) in enumerate(entries):
        if total <= target:
            break
        if protected:
            continue
        dropped.append(index)
        total = max(0, total - size)
    return dropped

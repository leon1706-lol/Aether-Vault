"""Which cache entries to drop to get back under budget (Lean model: `DriverEvict`).

Two segments: entries read once, and entries read again. The second may hold `KEPT_SHARE` percent of the budget; its oldest
move back to the young end of the first, where one more read brings them back."""
from __future__ import annotations

KEPT_SHARE = 80
EXPECTED_SECONDS = 600  # how long "likely read next" keeps an entry back


def stay(sizes: list[int], budget: int) -> int:
    """`sizes` are the entries read again, last used first. Returns how many of them stay in their segment: the longest run
    from the front that fits `KEPT_SHARE` percent of the budget."""
    total, cap = 0, budget * KEPT_SHARE // 100
    for kept, size in enumerate(sizes):
        total += size
        if total > cap:
            return kept
    return len(sizes)


def order_key(priority: int, expected: bool, again: bool, used: float) -> tuple[int, bool, bool, float]:
    """The smallest key is dropped first: a low priority; then what nobody is about to read; then what was read once; then
    the longest unused."""
    return priority, expected, again, used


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

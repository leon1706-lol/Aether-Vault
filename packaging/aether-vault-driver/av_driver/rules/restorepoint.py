"""Which restore points are kept (Lean model: `DriverRestorePoint`): the newest few, then one per hour, then one per day."""
from __future__ import annotations

NEWEST = 6
MAX_POINTS = 24
BUDGET = 10 << 30
HOUR, DAY = 3600, 86400


def bucket(age: int) -> int:
    """The hour a point of this age belongs to during the first day, afterwards its day."""
    return age // HOUR if age < DAY else 24 + age // DAY


def kept(ages: list[int], sizes: list[int], max_points: int = MAX_POINTS, budget: int = BUDGET) -> list[int]:
    """`ages` in seconds and `sizes` in bytes, newest first. Returns the indexes to keep. The newest one is always kept, even
    when it alone is over the budget."""
    out: list[int] = []
    buckets: set[int] = set()
    total = 0
    for index, (age, size) in enumerate(zip(ages, sizes)):
        if index >= NEWEST and bucket(age) in buckets:
            continue
        if len(out) >= max_points or (out and total + size > budget):
            continue
        out.append(index)
        buckets.add(bucket(age))
        total += size
    return out

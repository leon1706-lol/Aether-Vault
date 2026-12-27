"""What is fetched ahead for a way of reading (`av driver workload train --pattern`). A hint changes only the order and the
amount of prefetch, never the bytes a read returns (Lean model: `DriverHint`)."""
from __future__ import annotations

from collections.abc import Sequence

SEQUENTIAL, SHARD, RANDOM = "sequential", "shard", "random"
PATTERNS = (SEQUENTIAL, SHARD, RANDOM)


def ahead(pattern: str | None, sizes: Sequence[int], after: int, window: int, budget: int) -> list[int]:
    """The pieces to fetch next, in order, from position `after`: none for `random`, up to the whole budget for `sequential`
    and `shard`, and only the read-ahead window when no pattern was given. Never more bytes than the budget."""
    if pattern == RANDOM:
        return []
    limit = budget if pattern in (SEQUENTIAL, SHARD) else min(window, budget)
    found: list[int] = []
    total = 0
    for index in range(max(0, after), len(sizes)):
        total += sizes[index]
        if total > limit:
            break
        found.append(index)
    return found

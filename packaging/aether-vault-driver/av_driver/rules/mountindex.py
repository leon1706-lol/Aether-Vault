"""Finding a name in the mapped mount index without reading outside it (Lean model: `DriverMountIndex`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any


def inside(at: int, length: int, size: int) -> bool:
    """`length` bytes at `at` lie within a section of `size` bytes."""
    return at + length <= size


def children_inside(first: int, count: int, total: int) -> bool:
    """The children of a folder are rows of the table, and never its first row (the root)."""
    return count == 0 or (1 < first and first + count - 1 <= total)


def search(get: Callable[[int], Any], wanted: Any, low: int, high: int) -> int | None:
    """The row in `[low, high)` whose value is `wanted`, for values that rise from row to row."""
    while low < high:
        middle = (low + high) // 2
        found = get(middle)
        if found < wanted:
            low = middle + 1
        elif found > wanted:
            high = middle
        else:
            return middle
    return None

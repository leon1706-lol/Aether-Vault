"""Which pieces of a file a read touches (Lean model: `DriverReadPlan`)."""
from __future__ import annotations

from bisect import bisect_right
from typing import Sequence


def plan_read(sizes: Sequence[int], offset: int, length: int, starts: Sequence[int] | None = None) -> list[tuple[int, int, int]]:
    """`(piece index, offset inside the piece, bytes)` for reading `length` bytes at `offset` of a file made of pieces
    of the given sizes. Joined, the slices are exactly that part of the file; a read past the end is cut, and only
    pieces that are touched appear. `starts` (where each piece begins) lets a file of thousands of pieces be planned
    without walking them; whoever built it has checked the sizes."""
    if offset < 0 or length < 0 or (starts is None and any(size < 0 for size in sizes)):
        raise ValueError("offset, length and piece sizes must not be negative")
    out: list[tuple[int, int, int]] = []
    left = length
    skip = offset
    first = 0
    if starts is not None and starts:
        first = max(0, bisect_right(starts, offset) - 1)
        skip = offset - starts[first]
    for index in range(first, len(sizes)):
        size = sizes[index]
        if left == 0:
            break
        if size <= skip:
            skip -= size
            continue
        take = min(left, size - skip)
        out.append((index, skip, take))
        left -= take
        skip = 0
    return out

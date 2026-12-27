"""Which pieces of a file a read touches (Lean model: `DriverReadPlan`)."""
from __future__ import annotations

from typing import Sequence


def plan_read(sizes: Sequence[int], offset: int, length: int) -> list[tuple[int, int, int]]:
    """`(piece index, offset inside the piece, bytes)` for reading `length` bytes at `offset` of a file made of pieces
    of the given sizes. Joined, the slices are exactly that part of the file; a read past the end is cut, and only
    pieces that are touched appear."""
    if offset < 0 or length < 0 or any(size < 0 for size in sizes):
        raise ValueError("offset, length and piece sizes must not be negative")
    out: list[tuple[int, int, int]] = []
    left = length
    skip = offset
    for index, size in enumerate(sizes):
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

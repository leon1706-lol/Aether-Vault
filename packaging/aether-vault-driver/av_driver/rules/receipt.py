"""Which bytes of a file were served, as sorted ranges that never touch or overlap. Modelled in
`formal/AetherVaultFormal/DriverReceipt.lean`."""
from __future__ import annotations

from bisect import bisect_left, bisect_right


def add(ranges: list[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    """`ranges` with the half-open range [start, end) added; neighbours and overlaps become one."""
    out = list(ranges)
    merge(out, start, end)
    return out


def merge(ranges: list[tuple[int, int]], start: int, end: int) -> None:
    """`add` in place, for the list that grows with every read."""
    if start >= end:
        return
    # by bisection: a file read at random holds thousands of ranges, and this runs at every read
    first = bisect_left(ranges, start, key=lambda r: r[1])  # the first range that reaches `start`
    last = bisect_right(ranges, end, lo=first, key=lambda r: r[0])  # past the last one that begins by `end`
    if first < last:
        start, end = min(start, ranges[first][0]), max(end, ranges[last - 1][1])
    ranges[first:last] = [(start, end)]


def covered(ranges: list[tuple[int, int]]) -> int:
    return sum(high - low for low, high in ranges)


def status(ranges: list[tuple[int, int]], size: int) -> str:
    """"full" when every byte was served, "partial" when some were, "none" when nothing was. An empty file that was
    opened has been read in full."""
    if size == 0 or ranges == [(0, size)]:
        return "full"
    return "partial" if ranges else "none"

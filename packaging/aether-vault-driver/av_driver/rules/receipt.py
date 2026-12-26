"""Which bytes of a file were served, as sorted ranges that never touch or overlap. Modelled in
`formal/AetherVaultFormal/DriverReceipt.lean`."""
from __future__ import annotations


def add(ranges: list[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    """`ranges` with the half-open range [start, end) added; neighbours and overlaps become one."""
    if start >= end:
        return list(ranges)
    out: list[tuple[int, int]] = []
    for at, (low, high) in enumerate(ranges):
        if end < low:
            return out + [(start, end)] + ranges[at:]
        if high < start:
            out.append((low, high))
        else:
            start, end = min(start, low), max(end, high)
    return out + [(start, end)]


def covered(ranges: list[tuple[int, int]]) -> int:
    return sum(high - low for low, high in ranges)


def status(ranges: list[tuple[int, int]], size: int) -> str:
    """"full" when every byte was served, "partial" when some were, "none" when nothing was. An empty file that was
    opened has been read in full."""
    if size == 0 or ranges == [(0, size)]:
        return "full"
    return "partial" if ranges else "none"

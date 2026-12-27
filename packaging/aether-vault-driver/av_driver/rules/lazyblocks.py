"""Lazy copy-up: a changed large file takes a block from its base version only when it is needed (Lean model: `DriverLazyBlocks`).

A block is `present` once the upper file holds it. A missing byte comes from the base below `limit` (the base size, lowered
by every shortening) and from the upper file from there on."""
from __future__ import annotations

from collections.abc import Container


def touched(offset: int, length: int, block: int) -> range:
    """The blocks that hold any byte of [offset, offset+length)."""
    if length <= 0:
        return range(0)
    return range(offset // block, (offset + length - 1) // block + 1)


def to_fill(offset: int, length: int, block: int, limit: int, present: Container[int]) -> list[int]:
    """The blocks a write must first take from the base: missing, holding base bytes, and not overwritten in full."""
    out = []
    for b in touched(offset, length, block):
        start, end = b * block, min((b + 1) * block, limit)
        if b not in present and start < limit and not (offset <= start and end <= offset + length):
            out.append(b)
    return out


def segments(offset: int, length: int, block: int, limit: int, present: Container[int]) -> list[tuple[bool, int, int]]:
    """(from the base, offset, length) pieces that cover the requested range in order."""
    out: list[tuple[bool, int, int]] = []
    position, end = offset, offset + length
    while position < end:
        b = position // block
        base = b not in present and position < limit
        stop = min(end, (b + 1) * block, limit) if base else min(end, (b + 1) * block)
        if out and out[-1][0] == base:
            out[-1] = (base, out[-1][1], out[-1][2] + stop - position)
        else:
            out.append((base, position, stop - position))
        position = stop
    return out


def shortened(limit: int, size: int) -> int:
    """The limit after the file was cut to `size`: what was cut never comes back from the base."""
    return min(limit, size)

"""How a large object is fetched in parallel ranges: how it is cut, and how many ranges are asked for at once.

Modelled in `formal/AetherVaultFormal/DriverConnections.lean`."""
from __future__ import annotations

START = 4


def ranges(size: int, piece: int) -> list[tuple[int, int]]:
    """`[0, size)` as consecutive ranges of `piece` bytes, the last one shorter."""
    if piece <= 0:
        return []
    return [(low, min(low + piece, size)) for low in range(0, size, piece)]


def start(ceiling: int) -> int:
    return max(1, min(START, ceiling))


def after(count: int, ceiling: int, before: int, rate: int, failed: bool) -> int:
    """The number for the next round: halved after an error, one more while the rate (bytes a second) rose by 5 per cent."""
    if failed:
        return max(1, count // 2)
    if before == 0 or rate * 100 >= before * 105:
        return max(1, min(count + 1, ceiling))
    return max(1, min(count, ceiling))

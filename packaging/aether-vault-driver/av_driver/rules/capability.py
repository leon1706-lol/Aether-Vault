"""What is available and which protocol version two sides speak (Lean model: `DriverCapability`)."""
from __future__ import annotations

from typing import Sequence

NONE, FALLBACK, FULL = 0, 1, 2  # a layer's level for one capability


def effective(levels: Sequence[int]) -> int:
    """The capability that is really available: the lowest level of all layers. No layers means full."""
    return min(levels, default=FULL)


def negotiate(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    """Same major version: the lower minor. Different majors: no common version. The result does not depend on the order."""
    if a[0] != b[0]:
        return None
    return (a[0], min(a[1], b[1]))

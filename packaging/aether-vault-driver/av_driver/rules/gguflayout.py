"""How a GGUF file is cut into pieces (Lean model: `GgufLayout`; the same rule runs in `src/core.cpp`)."""
from __future__ import annotations

from collections.abc import Sequence


def piece_sizes(header_end: int, alignment: int, total: int, offsets: Sequence[int]) -> list[int] | None:
    """Sizes, in file order, of the header piece and one piece per tensor, covering the file exactly: alignment padding belongs to
    the piece before it. `header_end` is where the tensor list ends, `offsets` the tensors' places relative to the aligned data
    start. None when the description does not fit the file, which then stays one piece."""
    if alignment <= 0 or alignment & (alignment - 1) or not offsets or any(o % alignment for o in offsets):
        return None
    start = (header_end + alignment - 1) // alignment * alignment
    bounds = [0, *(start + o for o in sorted(offsets)), total]
    if any(a >= b for a, b in zip(bounds, bounds[1:])):
        return None
    return [b - a for a, b in zip(bounds, bounds[1:])]

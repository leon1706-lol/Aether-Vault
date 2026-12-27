"""Whether a tensor list fits its file (Lean model: `DriverTensorView`)."""
from __future__ import annotations

from collections.abc import Sequence


def problem(data_start: int, total: int, tensors: Sequence[tuple[int, int, int, int]]) -> str | None:
    """Why `tensors`, rows of (begin, end, elements, width) with begin and end counted from `data_start`, cannot describe a file
    of `total` bytes, or None. A width of 0 means the type's size is unknown: its range is checked, its length is not."""
    if data_start > total:
        return "bad_range"
    for begin, end, elements, width in tensors:
        if begin > end or data_start + end > total:
            return "bad_range"
        if width and end - begin != elements * width:
            return "bad_size"
    ranges = sorted((begin, end) for begin, end, _elements, _width in tensors)
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        return "overlap"
    return None

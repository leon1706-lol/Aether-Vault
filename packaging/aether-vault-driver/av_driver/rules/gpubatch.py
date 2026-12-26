"""Small tensors share one transfer (Lean model: `DriverGpuBatch`): packed tensors never overlap, a batch never exceeds the
staging buffer, and a tensor larger than the buffer travels alone, in pieces."""
from __future__ import annotations

from collections.abc import Sequence

Slot = tuple[int, int, int]  # (tensor index, offset in the batch, size)


def pack(sizes: Sequence[int], capacity: int, align: int = 16) -> list[list[Slot]]:
    """Batches in input order. A tensor that does not fit beside the others starts a new batch, so one larger than
    `capacity` is alone in its batch; empty tensors need no transfer and are left out."""
    batches: list[list[Slot]] = []
    current: list[Slot] = []
    used = 0
    for index, size in enumerate(sizes):
        if size <= 0:
            continue
        offset = (used + align - 1) // align * align
        if current and offset + size > capacity:
            batches.append(current)
            current, offset = [], 0
        current.append((index, offset, size))
        used = offset + size
    if current:
        batches.append(current)
    return batches

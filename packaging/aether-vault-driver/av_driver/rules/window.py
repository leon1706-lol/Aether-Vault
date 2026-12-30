"""Which bytes of a file arriving in parallel ranges may be hashed already: only the run from the start that is all there.
Modelled in `formal/AetherVaultFormal/DriverRangeWindow.lean`."""
from __future__ import annotations

from collections.abc import Iterable


def reach(done: Iterable[tuple[int, int]], hashed: int) -> int:
    """How far hashing may go from `hashed`, given the half-open ranges that have arrived."""
    for low, high in sorted(done):
        if low > hashed:
            break
        hashed = max(hashed, high)
    return hashed

"""What a refreshed mount still has to fetch (Lean model: `DriverRefresh`)."""
from __future__ import annotations

from typing import List


def to_fetch(held: List[int] | List[str], new: List[int] | List[str]) -> list:
    """The pieces of `new` that are not in `held`, each once, in the order of the new version."""
    seen = set(held)
    out: list = []
    for piece in new:
        if piece not in seen:
            seen.add(piece)
            out.append(piece)
    return out

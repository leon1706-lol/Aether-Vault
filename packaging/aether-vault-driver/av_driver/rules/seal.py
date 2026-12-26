"""When a sealed job may start, and what it may see (Lean model: `DriverSeal`). Files are (path id, content id)."""
from __future__ import annotations

from collections.abc import Sequence

File = tuple[int, int]


def within(files: Sequence[File], allowed: Sequence[File]) -> bool:
    known = set(allowed)
    return all(f in known for f in files)


def runnable(unchanged: bool, released: bool, now: int, expires: int, sealed: Sequence[File], tree: Sequence[File]) -> bool:
    """An unchanged, unreleased, unexpired bundle whose version holds exactly the sealed files."""
    return unchanged and not released and now < expires and within(tree, sealed) and within(sealed, tree)

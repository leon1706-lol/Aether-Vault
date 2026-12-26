"""Looking names up in an immutable tree, and finding names that differ only by case (Lean model: `DriverPaths`)."""
from __future__ import annotations

from typing import Callable, Sequence

Path = tuple[str, ...]


def good_name(name: str) -> bool:
    """A component the mount accepts: not empty, not `.` or `..`, no `/`, no NUL."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\0" not in name


def good_path(parts: Sequence[str]) -> bool:
    return bool(parts) and all(good_name(p) for p in parts)


def lookup(tree: Sequence[Sequence[str]], parts: Sequence[str]) -> Path | None:
    """The tree's own copy of `parts`, or None. Nothing outside the tree is ever returned."""
    if not good_path(parts):
        return None
    wanted = tuple(parts)
    for entry in tree:
        if tuple(entry) == wanted:
            return tuple(entry)
    return None


def case_collisions(fold: Callable[[str], str], tree: Sequence[Sequence[str]]) -> list[tuple[Path, Path]]:
    """Ordered pairs of different paths that are the same after `fold` of every component. None is dropped or merged."""
    entries = [tuple(p) for p in tree]
    folded = [tuple(fold(c) for c in p) for p in entries]
    return [(a, b) for i, a in enumerate(entries) for j, b in enumerate(entries) if a != b and folded[i] == folded[j]]

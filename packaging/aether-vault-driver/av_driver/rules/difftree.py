"""What differs between two versions, and what a difference mount shows (`--diff A..B`): the earlier side of everything that
was removed or changed under `old/`, the later side of everything added or changed under `new/`, nothing else."""
from __future__ import annotations

from collections.abc import Mapping


def split_range(text: str) -> tuple[str, str, bool] | None:
    """(A, B, from the common ancestor) for `A..B` or `A...B`, None when it is neither."""
    for dots, common in (("...", True), ("..", False)):
        first, found, second = text.partition(dots)
        if found:
            valid = bool(first) and bool(second) and not first.endswith(".") and not second.startswith(".") and ".." not in second
            return (first, second, common) if valid else None
    return None


def sides(before: Mapping[str, str], after: Mapping[str, str]) -> tuple[list[str], list[str], list[str]]:
    """(added, removed, changed) paths, sorted. Both maps are path -> content hash."""
    added = sorted(p for p in after if p not in before)
    removed = sorted(p for p in before if p not in after)
    changed = sorted(p for p in before if p in after and before[p] != after[p])
    return added, removed, changed


def renames(before: Mapping[str, str], after: Mapping[str, str], added: list[str], removed: list[str]) -> list[tuple[str, str]]:
    """(old path, new path) where a removed and an added file have the same content, each used once."""
    free = list(added)
    found = []
    for old in removed:
        for new in free:
            if after[new] == before[old]:
                found.append((old, new))
                free.remove(new)
                break
    return found

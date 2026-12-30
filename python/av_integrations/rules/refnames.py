"""Branch and tag names of another tool become flat AV names; two different names never become the same one, also on a
file system that ignores case. Proven in `formal/AetherVaultFormal/RefNameMap.lean`."""
from __future__ import annotations

from collections.abc import Iterable

LONGEST = 180  # leaves room for the number that keeps two names apart
_KEPT = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")


def flat_name(name: str) -> str:
    """One name, without looking at others."""
    out = "".join(c if c in _KEPT else "-" for c in name)[:LONGEST]
    while ".." in out:
        out = out.replace("..", ".")
    out = out.lstrip(".")
    if out.endswith(".lock"):
        out = out[:-5] + "-lock"
    return out or "unnamed"


def flat_names(names: Iterable[str]) -> dict[str, str]:
    """Every name to its own AV name. Names that already are valid keep theirs; the others get a number when taken."""
    wanted = sorted(set(names), key=lambda name: (flat_name(name) != name, name))
    taken: set[str] = set()
    result: dict[str, str] = {}
    for name in wanted:
        base = flat_name(name)
        candidate, number = base, 1
        while candidate.lower() in taken:
            number += 1
            candidate = f"{base}-{number}"
        taken.add(candidate.lower())
        result[name] = candidate
    return result

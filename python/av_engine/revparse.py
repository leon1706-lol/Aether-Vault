"""Pure parsing and walking of revision expressions: `BASE`, `BASE~N`, `BASE^`, `BASE^N`.

No I/O: the walk takes a `parents_of(commit_id) -> list[str]` function, so the algebra is
checkable on its own (`~a~b == ~(a+b)`, `^ == ~1`).
"""
from __future__ import annotations

import re
from collections.abc import Callable

_OP = re.compile(r"([~^])(\d*)")


def parse_rev(rev: str) -> tuple[str, list[tuple[str, int]]]:
    """Splits `rev` into its base name and a list of ("~"|"^", n) steps.

    `~` and `^` default to 1; `~N` goes N first-parents back; `^N` picks the Nth parent
    (`^0` is the commit itself). Raises ValueError on an empty base or stray text."""
    rev = rev.strip()
    cut = len(rev)
    for index, char in enumerate(rev):
        if char in "~^":
            cut = index
            break
    base, tail = rev[:cut], rev[cut:]
    if not base:
        raise ValueError(f"empty revision base in {rev!r}")
    ops: list[tuple[str, int]] = []
    position = 0
    while position < len(tail):
        match = _OP.match(tail, position)
        if not match:
            raise ValueError(f"cannot parse revision {rev!r}")
        ops.append((match.group(1), int(match.group(2)) if match.group(2) else 1))
        position = match.end()
    return base, ops


def walk(start: str, ops: list[tuple[str, int]], parents_of: Callable[[str], list[str]]) -> str | None:
    """Applies `ops` to `start`; None when a step runs off the history."""
    current: str | None = start
    for kind, count in ops:
        if current is None:
            return None
        if kind == "~":
            for _ in range(count):
                parents = parents_of(current)
                if not parents:
                    return None
                current = parents[0]
        elif count != 0:
            parents = parents_of(current)
            if count > len(parents):
                return None
            current = parents[count - 1]
    return current


def is_hex_prefix(text: str) -> bool:
    return 4 <= len(text) <= 64 and all(c in "0123456789abcdef" for c in text.lower())


def pick_prefix(prefix: str, candidates: list[str]) -> tuple[str | None, list[str]]:
    """(the one match, all matches) among `candidates` for a hash prefix: an exact match
    wins, otherwise exactly one prefix match is needed (several means ambiguous)."""
    prefix = prefix.lower()
    if prefix in candidates:
        return prefix, [prefix]
    hits = sorted(c for c in candidates if c.startswith(prefix))
    return (hits[0] if len(hits) == 1 else None), hits

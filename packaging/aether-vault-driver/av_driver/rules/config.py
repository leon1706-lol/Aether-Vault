"""Which configuration entries are accepted (Lean model: `DriverConfig`)."""
from __future__ import annotations

from typing import Mapping, Sequence


def limit_ok(low: int, high: int, value: int) -> bool:
    return low <= value <= high


def entry_ok(table: Mapping[str, tuple[int, int]], key: str, value: int) -> bool:
    """A known key with a value inside its range. An unknown key is never accepted, so it cannot loosen a limit."""
    if key not in table:
        return False
    low, high = table[key]
    return limit_ok(low, high, value)


def all_ok(table: Mapping[str, tuple[int, int]], entries: Sequence[tuple[str, int]]) -> bool:
    return all(entry_ok(table, key, value) for key, value in entries)

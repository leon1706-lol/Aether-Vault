"""Which files a stopped process left in the cache store may be removed (Lean model: `DriverSweep`)."""
from __future__ import annotations


def remove(temporary: bool, indexed: bool, owner_alive: bool, age: int, min_age: int) -> bool:
    """A temporary file goes when its writer is gone. An object goes only when it never reached the index and is old enough
    that no writer can still be between publishing and indexing it."""
    if temporary:
        return not owner_alive
    return not indexed and age >= min_age

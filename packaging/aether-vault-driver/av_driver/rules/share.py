"""One copy of a model on the card for several programs (Lean model: `DriverShare`): the memory is freed only when no
program uses it, and a program that died no longer counts."""
from __future__ import annotations

from collections.abc import Set

State = tuple[frozenset[int], bool]  # (programs using it, freed)
NEW: State = (frozenset(), False)


def join(state: State, pid: int) -> tuple[State, bool]:
    """False when the copy is already gone: the program loads its own."""
    users, freed = state
    if freed:
        return state, False
    return (users | {pid}, False), True


def leave(state: State, pid: int) -> State:
    users, freed = state
    if pid not in users:
        return state
    rest = users - {pid}
    return rest, freed or not rest


def reap(state: State, alive: Set[int]) -> State:
    """Takes out every program that is no longer running."""
    users, freed = state
    rest = users & alive
    return rest, freed or (bool(users) and not rest)

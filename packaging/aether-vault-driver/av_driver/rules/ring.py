"""GPU staging buffers and the order of results (Lean model: `DriverRing`): a buffer is never filled again while a copy from
it is still running, at most `buffers` copies run at once, and results are handed out in the order they were asked for."""
from __future__ import annotations

from collections.abc import Sequence

# (free buffers, running copies as (buffer, sequence number) oldest first)
State = tuple[tuple[int, ...], tuple[tuple[int, int], ...]]


def new(buffers: int) -> State:
    return tuple(range(buffers)), ()


def submit(state: State, sequence: int) -> tuple[State, int]:
    """Takes a free buffer for copy `sequence`; -1 and the state unchanged when every buffer is in flight."""
    free, running = state
    if not free:
        return state, -1
    return (free[1:], (*running, (free[0], sequence))), free[0]


def complete(state: State, buffer: int) -> State:
    """The copy from `buffer` finished; an unknown buffer changes nothing."""
    free, running = state
    if all(b != buffer for b, _ in running):
        return state
    return (*free, buffer), tuple((b, s) for b, s in running if b != buffer)


def deliver(done: Sequence[int], next_one: int) -> tuple[list[int], int]:
    """Of the finished sequence numbers, those that may be handed out now: the unbroken run that starts at `next_one`."""
    finished = set(done)
    out: list[int] = []
    while next_one in finished:
        out.append(next_one)
        next_one += 1
    return out, next_one

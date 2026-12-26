"""A token bucket for transfer rates (Lean model: `DriverBandwidth`). Integers only: bytes and milliseconds."""
from __future__ import annotations

Event = tuple[str, int]


def step(burst: int, rate_per_ms: int, tokens: int, event: Event) -> tuple[int, int]:
    """(tokens left, bytes granted) after one event. ("tick", ms) refills, capped at `burst`; ("take", n) grants all n or nothing."""
    kind, amount = event
    if kind == "tick":
        return min(burst, tokens + rate_per_ms * amount), 0
    if amount <= tokens:
        return tokens - amount, amount
    return tokens, 0


def run(burst: int, rate_per_ms: int, tokens: int, events: list[Event]) -> tuple[int, int]:
    """(tokens left, total bytes granted) after all events."""
    granted = 0
    for event in events:
        tokens, got = step(burst, rate_per_ms, tokens, event)
        granted += got
    return tokens, granted

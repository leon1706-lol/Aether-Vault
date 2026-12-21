"""How long and how often a failed transfer is tried again (Lean model: `DriverRetry`)."""
from __future__ import annotations

#: Statuses worth another try; 0 stands for a connection that failed before any answer.
RETRYABLE = (0, 408, 429, 500, 502, 503, 504)


def retryable(status: int) -> bool:
    """A rejected credential (401, 403) or a missing object (404) never gets better by waiting."""
    return status in RETRYABLE


def ceiling(base_ms: int, cap_ms: int, attempt: int) -> int:
    """The longest wait before retry number `attempt` (counted from 0): doubling, capped. Jitter picks a value up to it."""
    return min(cap_ms, base_ms << attempt)


def schedule(attempts: int, base_ms: int, cap_ms: int, total_ms: int) -> list[int]:
    """The waits (their ceilings) between `attempts` tries: at most attempts - 1, and never more than `total_ms` in all."""
    waits: list[int] = []
    spent = 0
    for attempt in range(max(attempts - 1, 0)):
        wait = ceiling(base_ms, cap_ms, attempt)
        if spent + wait > total_ms:
            break
        waits.append(wait)
        spent += wait
    return waits

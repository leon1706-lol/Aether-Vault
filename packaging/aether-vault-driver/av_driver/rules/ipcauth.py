"""Who may talk to the runtime: MAC, freshness, nonce memory (Lean model: `DriverIpcAuth`)."""
from __future__ import annotations

from typing import Sequence

Seen = list[tuple[int, int]]  # (nonce, timestamp)


def prune(window: int, now: int, seen: Sequence[tuple[int, int]]) -> Seen:
    """Forget nonces whose timestamp is too old to pass the freshness check any more."""
    return [e for e in seen if now <= e[1] + window]


def classify(window: int, cap: int, seen: Sequence[tuple[int, int]], nonce: int, ts: int, now: int, mac_ok: bool) -> str:
    if not mac_ok:
        return "bad_mac"
    if ts + window < now or now + window < ts:
        return "stale"
    kept = prune(window, now, seen)
    if nonce in {e[0] for e in kept}:
        return "replay"
    if cap <= len(kept):
        return "busy"
    return "accept"


def decide(window: int, cap: int, seen: Sequence[tuple[int, int]], nonce: int, ts: int, now: int,
           mac_ok: bool) -> tuple[str, Seen]:
    """The verdict and the new nonce memory. Only an accept changes it; when it is full, requests are refused."""
    verdict = classify(window, cap, seen, nonce, ts, now, mac_ok)
    if verdict == "accept":
        return verdict, [(nonce, ts)] + prune(window, now, seen)
    return verdict, list(seen)

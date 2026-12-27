"""Which cached objects a job's protection keeps (Lean model: `DriverJobExpiry`). A protection holds until it is released or expires."""
from __future__ import annotations


def active(now: int, expires: int, released: bool) -> bool:
    return not released and now < expires


def kept(now: int, holds: list[tuple[int, bool, int]]) -> list[int]:
    """Digests (ids) kept by the active holds, one entry per hold, in the holds' order; each hold is (expires, released, id)."""
    return [digest for expires, released, digest in holds if active(now, expires, released)]

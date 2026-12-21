"""Who may read which cached object (Lean model: `DriverGrants`). A grant is (scope, digest, expires_at)."""
from __future__ import annotations

from collections.abc import Hashable

Grant = tuple[Hashable, Hashable, int]


def allowed(grants: list[Grant], scope: Hashable, digest: Hashable, now: int) -> bool:
    """True only for a grant of this very scope and digest that has not expired. Other scopes' grants never count."""
    return any(s == scope and d == digest and now < expires for s, d, expires in grants)


def revoke(grants: list[Grant], scope: Hashable) -> list[Grant]:
    """Drops every grant of one scope (logout, lock, a 401 or 403)."""
    return [g for g in grants if g[0] != scope]


def expire(grants: list[Grant], now: int) -> list[Grant]:
    """Drops the grants that ran out."""
    return [g for g in grants if now < g[2]]

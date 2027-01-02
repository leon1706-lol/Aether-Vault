"""Which plan applies to a customer and whether it may still write. Pure: the caller passes `now` (naive UTC)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from av_core import pricing

ACTIVE, GRACE, READ_ONLY, EXPIRED = "active", "grace", "read_only", "expired"
STATES = (ACTIVE, GRACE, READ_ONLY, EXPIRED)
#: Highest priority first.
SOURCE_KINDS = ("license", "subscription", "trial")
STAFF_PLAN = "enterprise"
FREE_PLAN = "private"


@dataclass(frozen=True)
class Source:
    """One reason a customer has a plan. `ends_at` is when it stops (None for a renewing subscription);
    `failed_at` is the first unpaid renewal."""

    kind: str
    plan: str
    ends_at: datetime | None = None
    failed_at: datetime | None = None


def _state_after(lapse: datetime, grace_days: int, read_only_days: int, now: datetime) -> str:
    if now < lapse:
        return ACTIVE
    if now < lapse + timedelta(days=grace_days):
        return GRACE
    if now < lapse + timedelta(days=grace_days + read_only_days):
        return READ_ONLY
    return EXPIRED


def access_state(source: Source, now: datetime, catalog: dict | None = None) -> str:
    """The worse of two clocks: the end date, and an unpaid renewal."""
    catalog = catalog or pricing.load_catalog()
    if source.kind not in SOURCE_KINDS:
        raise ValueError(f"unknown source kind '{source.kind}'")
    read_only_days = catalog["read_only_days"]
    states = [ACTIVE]
    if source.ends_at is not None:
        # A cancelled or refunded subscription stops on its end date; grace is only for failed payments.
        grace = 0 if source.kind == "subscription" else catalog["grace_days"][source.kind]
        states.append(_state_after(source.ends_at, grace, read_only_days, now))
    if source.failed_at is not None:
        states.append(_state_after(source.failed_at, catalog["grace_days"]["subscription"], read_only_days, now))
    return max(states, key=STATES.index)


def effective_plan(sources: list[Source], now: datetime, platform_role: str | None = None,
                   catalog: dict | None = None) -> dict:
    """Staff role, then the first usable license, subscription or trial, then a read-only one, then free."""
    if platform_role in ("admin", "developer"):
        return {"plan": STAFF_PLAN, "source": "platform", "state": ACTIVE}
    catalog = catalog or pricing.load_catalog()
    ranked = sorted(sources, key=lambda s: SOURCE_KINDS.index(s.kind))
    states = [(s, access_state(s, now, catalog)) for s in ranked]
    for wanted in ((ACTIVE, GRACE), (READ_ONLY,)):
        for source, state in states:
            if state in wanted:
                return {"plan": source.plan, "source": source.kind, "state": state}
    return {"plan": FREE_PLAN, "source": "free", "state": EXPIRED if states else ACTIVE}

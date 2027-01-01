"""A workspace's plan right now: what it may still do and how much it may store.

The rules are in `plan_rules.py`; this reads the sources (license, subscription, trial) from the database. On a
self-hosted server a workspace without any source is unrestricted; in the cloud it is on the free plan, which has
no cloud storage."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select

from av_core import pricing
from . import edition, entitlements, plan_rules
from .database import system_session_factory
from .models import DBLicense, DBSubscription, DBTenant, DBTrial, DBUser, utcnow_naive

_TTL_SECS = float(os.environ.get("AV_PLAN_CACHE_SECS", "10"))
_cache: dict[tuple[str, str | None], tuple[float, "State | None"]] = {}


@dataclass(frozen=True)
class State:
    plan: str
    source: str
    access: str
    users: int
    storage_limit: int | None  # bytes; None = unlimited

    @property
    def read_only(self) -> bool:
        if self.access in (plan_rules.READ_ONLY, plan_rules.EXPIRED):
            return True
        return edition.is_cloud() and not pricing.is_paid(self.plan)

    @property
    def reason(self) -> str:
        if self.source == "free":
            return "trial_ended" if self.access == plan_rules.EXPIRED else "no_plan"
        return f"{self.source}_ended"


def forget(tenant_id: str | None = None) -> None:
    for key in [k for k in _cache if tenant_id is None or k[0] == tenant_id]:
        del _cache[key]


async def sources_of(db, tenant_id: str, now: datetime) -> tuple[list[plan_rules.Source], dict]:
    """The sources and, per source kind, the row behind the first of them; `db` must be a bypass session."""
    sources, rows = [], {}
    subscriptions = (await db.execute(select(DBSubscription).where(
        DBSubscription.tenant_id == tenant_id, DBSubscription.status != "pending")
        .order_by(DBSubscription.created_at.desc()))).scalars().all()
    for row in subscriptions:
        sources.append(plan_rules.Source("subscription", row.plan, ends_at=row.ends_at, failed_at=row.failed_at))
        rows.setdefault("subscription", row)
    licenses = (await db.execute(select(DBLicense).where(
        DBLicense.tenant_id == tenant_id, DBLicense.revoked_at.is_(None), DBLicense.starts_at <= now)
        .order_by(DBLicense.ends_at.desc()))).scalars().all()
    for row in licenses:
        sources.append(plan_rules.Source("license", row.plan, ends_at=row.ends_at))
        rows.setdefault("license", row)
    trials = (await db.execute(select(DBTrial).where(
        DBTrial.workspace_id == tenant_id, DBTrial.reset_at.is_(None)))).scalars().all()
    for row in trials:
        sources.append(plan_rules.Source("trial", pricing.load_catalog()["trial"]["plan"], ends_at=row.ends_at))
        rows.setdefault("trial", row)
    return sources, rows


async def _active_users(db, tenant_id: str) -> int:
    return (await db.execute(select(func.count()).select_from(DBUser).where(
        DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None), DBUser.status != "suspended"))).scalar() or 0


def _storage_limit(chosen: dict, rows: dict, users: int, catalog: dict) -> int:
    plan = catalog["plans"].get(chosen["plan"])
    if chosen["source"] == "trial":
        return catalog["trial"]["storage_gb"] * catalog["gb_bytes"]
    subscription = rows.get("subscription") if chosen["source"] == "subscription" else None
    if subscription is not None:  # what the customer bought, until a price change may move them
        users = subscription.users
        gigabytes = subscription.price["storage_gb"] + subscription.price["storage_per_user_gb"] * users
    else:
        gigabytes = pricing.included_storage_gb(chosen["plan"], max(users, 1), catalog)
    if subscription is not None and subscription.storage_cap_cents and plan["overage_cents_per_gb"]:
        gigabytes += subscription.storage_cap_cents // plan["overage_cents_per_gb"]
    return gigabytes * catalog["gb_bytes"]


async def compute(db, tenant_id: str, platform_role: str | None = None, now: datetime | None = None) -> State | None:
    now = now or utcnow_naive()
    sources, rows = await sources_of(db, tenant_id, now)
    if not sources and not edition.is_cloud():
        return None
    catalog = pricing.load_catalog()
    chosen = plan_rules.effective_plan(sources, now, platform_role, catalog)
    users = await _active_users(db, tenant_id)
    limit = _storage_limit(chosen, rows, users, catalog) if chosen["source"] != "platform" else None
    return State(chosen["plan"], chosen["source"], chosen["state"], users, limit)


async def state_of(tenant_id: str, platform_role: str | None = None) -> State | None:
    """Cached for a few seconds: every write asks."""
    key = (tenant_id, platform_role)
    cached = _cache.get(key)
    if cached is not None and time.monotonic() - cached[0] < _TTL_SECS:
        return cached[1]
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        state = await compute(db, tenant_id, platform_role)
    _cache[key] = (time.monotonic(), state)
    return state


async def apply(db, tenant_id: str, now: datetime | None = None) -> State | None:
    """Writes the current plan into the workspace's entitlements, which seat limits and feature gates read."""
    state = await compute(db, tenant_id, now=now)
    forget(tenant_id)
    if state is None:
        return None
    tenant = await db.get(DBTenant, tenant_id)
    document = {"plan": state.plan}
    if state.source == "subscription":
        _, rows = await sources_of(db, tenant_id, now or utcnow_naive())
        document["seats"] = rows["subscription"].users  # the users that are paid for
    record = entitlements.normalize(document)
    if (tenant.settings or {}).get(entitlements.KEY) != record:
        tenant.settings = {**(tenant.settings or {}), entitlements.KEY: record}
    return state


async def require_feature(db, tenant_id: str, feature: str, platform_role: str | None = None) -> None:
    """403 when the workspace has a plan and that plan lacks the feature. Self-hosted without a plan has everything."""
    state = await compute(db, tenant_id, platform_role)
    if state is not None and feature not in pricing.features_of(state.plan):
        raise HTTPException(status_code=403, detail={"error": "plan_required", "reason": "not_in_plan",
                                                     "feature": feature})

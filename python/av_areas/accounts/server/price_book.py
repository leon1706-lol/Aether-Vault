"""Every price, changeable with one command.

A change is stored as an override of `plans.json` (row `plan:team`, `discount:founding`, `service:onboarding` in
`price_book`) with its history in `price_changes`. A running subscription keeps the figures it was sold with until the
notice rules let it move: cheaper at the next renewal, dearer for companies 30 days after the change, and for private
people only once they accepted."""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select

from av_core import pricing
from av_areas.accounts.server import platform_admin
from av_areas.accounts.server import accounts
from av_server import access, mailer
from av_areas.accounts.server.billing import base, service
from av_server.database import system_session_factory
from av_server.models import DBPriceBook, DBPriceChange, DBPriceConsent, DBSubscription, utcnow_naive
from av_core.price_rules import SECTIONS, PriceError, adjust, apply_to, below_cost, set_values, split_target

router = APIRouter()
logger = logging.getLogger(__name__)
_developer = Depends(access.require_platform("developer"))
_admin = Depends(access.require_platform("admin"))

#: A higher number is worse for a customer; a lower limit is worse too.
_LIMITS = ("included_users", "storage_gb", "storage_per_user_gb")
CONSENT_TTL = timedelta(days=90)


# ---------------------------------------------------------------------------
# Who may be moved
# ---------------------------------------------------------------------------

def worse_for(old: dict, new: dict, users: int, percent: int) -> bool:
    """Whether moving a subscription from `old` figures to `new` takes something from the customer."""
    if service.monthly_cents(new, users, percent) > service.monthly_cents(old, users, percent):
        return True
    if new["overage_cents_per_gb"] > old["overage_cents_per_gb"]:
        return True
    return any(new[f] is not None and (old[f] is None or new[f] < old[f]) for f in _LIMITS)


# ---------------------------------------------------------------------------
# Stored overrides
# ---------------------------------------------------------------------------

async def overrides(db) -> dict:
    rows = (await db.execute(select(DBPriceBook).where(
        DBPriceBook.key.startswith("plan:") | DBPriceBook.key.startswith("discount:")
        | DBPriceBook.key.startswith("service:")))).scalars().all()
    return {row.key: dict(row.data) for row in rows}


async def refresh(db=None) -> None:
    """Makes `pricing.load_catalog()` in this process use the stored prices."""
    if db is None:
        async with system_session_factory() as own:
            own.info["bypass_rls"] = True
            return await refresh(own)
    pricing.set_overrides(await overrides(db))


async def _store(db, key: str, values: dict) -> None:
    """Writes the override; a value back at the shipped one is dropped."""
    kind, name = split_target(key)
    shipped = pricing.shipped_catalog()[SECTIONS[kind][0]][name]
    row = await db.get(DBPriceBook, key)
    data = {**(row.data if row else {}), **values}
    data = {field: value for field, value in data.items() if shipped.get(field) != value}
    if not data:
        if row is not None:
            await db.delete(row)
    elif row is None:
        db.add(DBPriceBook(key=key, data=data))
    else:
        row.data = data
    await db.flush()


async def _subscriptions(db) -> list[DBSubscription]:
    return list((await db.execute(select(DBSubscription).where(
        DBSubscription.status.in_(("active", "past_due"))))).scalars())


async def preview(db, changes: list[dict]) -> dict:
    """Old and new prices, who is affected and what it does to the monthly income."""
    await refresh(db)
    current = pricing.load_catalog()
    after = apply_to(current, changes)
    touched = {split_target(c["key"])[1] for c in changes if c["key"].startswith("plan:")}
    affected, difference = 0, 0
    for row in await _subscriptions(db):
        if row.plan not in touched:
            continue
        affected += 1
        new = {**row.price, **service.figures(row.plan, after)}
        difference += (service.monthly_cents(new, row.users, row.discount_percent)
                       - service.monthly_cents(row.price, row.users, row.discount_percent))
    return {"changes": changes, "affected_customers": affected, "monthly_difference_cents": difference,
            "currency": current["currency"], "warnings": below_cost(after)}


async def _new_provider_prices(db, after: dict, changes: list[dict]) -> None:
    """The new amounts must exist at every configured provider before anything switches."""
    if base.mode() == "off":
        return
    providers = [name for name, variable in (("stripe", "AV_STRIPE_SECRET_KEY"), ("paddle", "AV_PADDLE_API_KEY"))
                 if os.environ.get(variable)]
    for change in changes:
        kind, plan = split_target(change["key"])
        if kind != "plan" or plan not in service.SUBSCRIBABLE:
            continue
        figures = service.figures(plan, after)
        for provider in providers:
            users = (figures["included_users"] or 0) + 1
            await service.provider_items(db, provider, plan, figures, users, 0)


async def _notify(db, rows: list[DBSubscription], change_ids: dict[str, str], after: dict, effective: datetime) -> None:
    if not mailer.configured():
        return
    for row in rows:
        if row.plan not in change_ids:
            continue
        new = {**row.price, **service.figures(row.plan, after)}
        if not worse_for(row.price, new, row.users, row.discount_percent):
            continue
        account, locale = await service._buyer(db, row)
        if account is None:
            continue
        values = {"plan": after["plans"][row.plan]["title"], "date": effective.date().isoformat(),
                  "old": f"{service.monthly_cents(row.price, row.users, row.discount_percent) / 100:.2f}",
                  "new": f"{service.monthly_cents(new, row.users, row.discount_percent) / 100:.2f}",
                  "currency": row.price["currency"]}
        if (row.price.get("buyer") or {}).get("kind") == "private":
            token = accounts._issue_token(db, "price_accept", account.email, account.id,
                                          {"change_id": change_ids[row.plan]})
            mailer.queue(db, account.email, "price_change_private", locale,
                         link=accounts._link("price_accept", token), **values)
        else:
            mailer.queue(db, account.email, "price_change", locale, **values)


async def commit_changes(db, changes: list[dict], actor: str, now: datetime | None = None) -> dict:
    """Stores the changes. Raises `base.BillingError` and keeps everything when a provider refuses a new price."""
    now = now or utcnow_naive()
    await refresh(db)
    current = pricing.load_catalog()
    after = apply_to(current, changes)
    await _new_provider_prices(db, after, changes)
    effective = now + timedelta(days=current["price_notice_days"])
    change_ids = {}
    for change in changes:
        await _store(db, change["key"], change["new"])
        row = DBPriceChange(key=change["key"], old=change["old"], new=change["new"], actor=actor, created_at=now,
                            effective_at=effective)
        db.add(row)
        await db.flush()
        if change["key"].startswith("plan:"):
            change_ids[split_target(change["key"])[1]] = row.id
    await _notify(db, await _subscriptions(db), change_ids, after, effective)
    return {"effective_at": effective.isoformat(), "changed": len(changes)}


async def undo_last(db, now: datetime | None = None) -> list[dict]:
    """Puts back the values of the newest change that was not undone yet."""
    newest = (await db.execute(select(DBPriceChange.created_at).where(DBPriceChange.undone_at.is_(None))
                               .order_by(DBPriceChange.created_at.desc()).limit(1))).scalar_one_or_none()
    if newest is None:
        return []
    rows = (await db.execute(select(DBPriceChange).where(
        DBPriceChange.created_at == newest, DBPriceChange.undone_at.is_(None)))).scalars().all()
    for row in rows:
        row.undone_at = now or utcnow_naive()
        await _store(db, row.key, row.old)
    return [{"key": row.key, "old": row.new, "new": row.old} for row in rows]


async def _driver(db, row: DBSubscription, account_id: str | None, private: bool, now: datetime) -> bool:
    """Whether a dearer price may be charged to this subscription now."""
    change = (await db.execute(select(DBPriceChange).where(
        DBPriceChange.key == f"plan:{row.plan}", DBPriceChange.undone_at.is_(None),
        DBPriceChange.created_at >= row.created_at).order_by(DBPriceChange.created_at.desc()).limit(1))) \
        .scalar_one_or_none()
    if change is None:
        return False
    if not private:
        return change.effective_at <= now
    return (await db.execute(select(DBPriceConsent.id).where(
        DBPriceConsent.account_id == account_id, DBPriceConsent.change_id == change.id))).scalar_one_or_none() \
        is not None


async def apply_to_subscriptions(db, now: datetime) -> int:
    """Run hourly: moves subscriptions that renew within two hours onto the current figures, where allowed."""
    await refresh(db)
    catalog = pricing.load_catalog()
    changed = set((await db.execute(select(DBPriceChange.key).distinct())).scalars())
    moved = 0
    rows = (await db.execute(select(DBSubscription).where(
        DBSubscription.status == "active", DBSubscription.period_end.is_not(None),
        DBSubscription.period_end <= now + timedelta(hours=2)))).scalars().all()
    for row in rows:
        if f"plan:{row.plan}" not in changed:
            continue
        new = {**row.price, **service.figures(row.plan, catalog)}
        if new == row.price:
            continue
        buyer = row.price.get("buyer") or {}
        if worse_for(row.price, new, row.users, row.discount_percent) and not await _driver(
                db, row, buyer.get("account_id"), buyer.get("kind") == "private", now):
            continue
        items = await service.provider_items(db, row.provider, row.plan, new, row.users, row.discount_percent)
        await service.adapter(row.provider).change_items(row.provider_subscription_id, items, prorate=False)
        row.price = new
        moved += 1
    return moved


async def accept(db, token: str) -> None:
    """The Accept button in the price mail."""
    row = await accounts._take_token(db, token, "price_accept")
    change_id = row.payload["change_id"]
    await db.execute(delete(DBPriceConsent).where(
        DBPriceConsent.account_id == row.account_id, DBPriceConsent.change_id == change_id))
    db.add(DBPriceConsent(account_id=row.account_id, change_id=change_id))
    accounts._audit(db, row.account_id, "price.accepted", details={"change_id": change_id})
    await db.commit()


# ---------------------------------------------------------------------------
# Admin routes
# ---------------------------------------------------------------------------

async def _requested(db, body: dict) -> list[dict]:
    """The changes a request body asks for: {"set": target, "values": {...}} or {"adjust": [plans], "by": ...}."""
    await refresh(db)
    catalog = pricing.load_catalog()
    try:
        if "set" in body:
            if not isinstance(body.get("values"), dict):
                raise PriceError("values are required")
            return set_values(catalog, str(body["set"]), body["values"])
        plans = body.get("adjust")
        if not isinstance(plans, list) or not plans:
            raise PriceError("give 'set' or 'adjust'")
        return adjust(catalog, [str(p) for p in plans], str(body.get("by") or ""), body.get("exact") is True)
    except PriceError as exc:
        raise accounts._fail(422, "invalid_price", message=str(exc))


@router.get("/api/platform/prices", dependencies=[_developer])
async def prices(db=Depends(accounts.system_db)):
    await refresh(db)
    catalog = pricing.load_catalog()
    waiting = []
    for row in await _subscriptions(db):
        new = {**row.price, **service.figures(row.plan, catalog)}
        buyer = row.price.get("buyer") or {}
        if buyer.get("kind") == "private" and worse_for(row.price, new, row.users, row.discount_percent):
            waiting.append({"workspace": row.tenant_id, "plan": row.plan})
    return {"currency": catalog["currency"], "plans": catalog["plans"], "discounts": catalog["discounts"],
            "services": catalog["services"], "not_accepted": waiting}


@router.post("/api/platform/prices/preview", dependencies=[_admin])
async def preview_route(request: Request, db=Depends(accounts.system_db)):
    result = await preview(db, await _requested(db, await accounts._body(request)))
    platform_admin._audit(db, request, "price.previewed", None)
    await db.commit()
    return result


@router.post("/api/platform/prices", dependencies=[_admin])
async def change_route(request: Request, db=Depends(accounts.system_db)):
    changes = await _requested(db, await accounts._body(request))
    if not changes:
        return {"changed": 0}
    try:
        result = await commit_changes(db, changes, platform_admin._actor(request))
    except base.BillingError as exc:
        await db.rollback()
        raise accounts._fail(502, "provider_refused", message=str(exc))
    platform_admin._audit(db, request, "price.changed", None, {"changes": changes})
    await db.commit()
    await refresh(db)
    return {**result, "changes": changes}


@router.post("/api/platform/prices/undo", dependencies=[_admin])
async def undo_route(request: Request, db=Depends(accounts.system_db)):
    changes = await undo_last(db)
    if not changes:
        raise accounts._fail(404, "nothing_to_undo")
    platform_admin._audit(db, request, "price.undone", None, {"changes": changes})
    await db.commit()
    await refresh(db)
    return {"changes": changes}


@router.get("/api/platform/prices/history", dependencies=[_developer])
async def history(limit: int = 100, db=Depends(accounts.system_db)):
    rows = (await db.execute(select(DBPriceChange).order_by(DBPriceChange.created_at.desc())
                             .limit(max(1, min(limit, 500))))).scalars().all()
    accepted = {}
    for consent in (await db.execute(select(DBPriceConsent.change_id))).scalars():
        accepted[consent] = accepted.get(consent, 0) + 1
    return [{"key": r.key, "old": r.old, "new": r.new, "actor": r.actor, "created_at": r.created_at.isoformat(),
             "effective_at": r.effective_at.isoformat(), "undone": r.undone_at is not None,
             "accepted": accepted.get(r.id, 0)} for r in rows]


async def keep_fresh(interval: float = 60.0) -> None:
    """Every server process picks up prices another one changed."""
    while True:
        await asyncio.sleep(interval)
        try:
            await refresh()
        except Exception:  # pragma: no cover - a database outage; the next round tries again
            logger.exception("could not reload the prices")

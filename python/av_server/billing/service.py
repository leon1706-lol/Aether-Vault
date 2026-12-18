"""What a subscription means for a workspace: items and prices, verified notifications, seats and extra storage.
Every function takes a bypass session and leaves the commit to the caller."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from .. import mailer, plan_state, pricing, usage
from ..models import (DBAccount, DBAuditLog, DBBillingEvent, DBDiscount, DBDiscountSlot, DBPriceBook, DBSubscription,
                      DBTenant, DBUser, utcnow_naive)
from . import base, paddle, stripe

SUBSCRIBABLE = ("pro", "team", "enterprise")
_FIGURES = ("base", "included_users", "per_user", "max_users", "storage_gb", "storage_per_user_gb",
            "overage_cents_per_gb")
RESERVATION = timedelta(hours=24)


def adapter(name: str):
    if name not in base.PROVIDERS:
        raise base.BillingError("unknown_provider", 404)
    return {"stripe": stripe, "paddle": paddle}[name]


def figures(plan: str, catalog: dict) -> dict:
    """The plan figures a new customer pays, kept with the subscription so later price changes are explicit."""
    return {**{key: catalog["plans"][plan][key] for key in _FIGURES}, "currency": catalog["currency"]}


async def members(db, tenant_id: str) -> int:
    return (await db.execute(select(func.count()).select_from(DBUser).where(
        DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None), DBUser.status != "suspended"))).scalar() or 0


def check_users(plan: str, users: int, have: int, catalog: dict) -> int:
    """The number of users to bill, or a refusal that says what to do."""
    record = catalog["plans"][plan]
    if not isinstance(users, int) or isinstance(users, bool) or users < 1:
        raise base.BillingError("invalid_users", 422)
    if record["max_users"] is not None:
        if have > record["max_users"]:  # the workspace does not fit this plan at all
            raise base.BillingError("remove_members", members=have, max_users=record["max_users"])
        if users > record["max_users"]:
            raise base.BillingError("too_many_users", offer="enterprise", max_users=record["max_users"])
    users = max(users, record["included_users"] or 1)
    if have > users:
        raise base.BillingError("remove_members", members=have, max_users=users)
    return users


def item_amounts(price: dict, users: int, percent: int = 0) -> list[tuple[str, int, int]]:
    """(kind, unit cents after discount, quantity) for each thing on the monthly bill."""
    def reduced(cents: int) -> int:
        return cents - pricing.round_half_up(cents * percent, 100)

    items = [("base", reduced(price["base"]), 1)] if price["base"] else []
    extra = max(0, users - (price["included_users"] or 0))
    if price["per_user"] and extra:
        items.append(("user", reduced(price["per_user"]), extra))
    return items


def monthly_cents(price: dict, users: int, percent: int = 0) -> int:
    return sum(cents * quantity for _, cents, quantity in item_amounts(price, users, percent))


# ---------------------------------------------------------------------------
# Provider prices (created once per amount, remembered with their meaning)
# ---------------------------------------------------------------------------

async def _book(db, key: str) -> dict | None:
    return (await db.execute(select(DBPriceBook.data).where(DBPriceBook.key == key))).scalar_one_or_none()


async def _provider_price(db, provider: str, plan: str, kind: str, cents: int, currency: str) -> str:
    wanted = f"provider_price_for:{provider}:{base.mode()}:{plan}:{kind}:{cents}:{currency}"
    found = await _book(db, wanted)
    if found:
        return found["id"]
    title = pricing.load_catalog()["plans"][plan]["title"]
    label = f"Aether-Vault {title}" + (" (per user)" if kind == "user" else "")
    price_id = await adapter(provider).create_price(cents, currency, label)
    db.add(DBPriceBook(key=wanted, data={"id": price_id}))
    db.add(DBPriceBook(key=f"provider_price:{provider}:{price_id}", data={"plan": plan, "kind": kind, "cents": cents}))
    await db.flush()
    return price_id


async def provider_items(db, provider: str, plan: str, price: dict, users: int, percent: int) -> list[tuple[str, int]]:
    return [(await _provider_price(db, provider, plan, kind, cents, price["currency"]), quantity)
            for kind, cents, quantity in item_amounts(price, users, percent)]


async def _meaning(db, provider: str, items: list[tuple[str, int]]) -> tuple[str, int] | None:
    """(plan, users) from the provider's items; None when they are not prices we created."""
    plan, extra = None, 0
    for price_id, quantity in items:
        record = await _book(db, f"provider_price:{provider}:{price_id}")
        if record is None:
            continue
        plan = record["plan"]
        if record["kind"] == "user":
            extra += int(quantity)
    if plan is None:
        return None
    included = pricing.load_catalog()["plans"][plan]["included_users"] or 0
    return plan, max(1, included + extra)


# ---------------------------------------------------------------------------
# Discounts
# ---------------------------------------------------------------------------

async def discount_percent(db, tenant_id: str, plan: str, now: datetime) -> int:
    """The largest discount the workspace holds for this plan; reserves a founding place if one is free."""
    catalog = pricing.load_catalog()
    rows = (await db.execute(select(DBDiscount.percent, DBDiscount.program).where(
        DBDiscount.tenant_id == tenant_id, DBDiscount.starts_at <= now,
        (DBDiscount.ends_at.is_(None)) | (DBDiscount.ends_at > now)))).all()
    held = max((percent for percent, program in rows
                if plan in catalog["discounts"].get(program, {}).get("plans", [plan])), default=0)
    founding = catalog["discounts"]["founding"]
    if plan not in founding["plans"] or founding["percent"] <= held:
        return held
    return founding["percent"] if await _reserve_founding(db, tenant_id, founding["limit"], now) else held


async def _reserve_founding(db, tenant_id: str, limit: int, now: datetime) -> bool:
    await db.execute(delete(DBDiscountSlot).where(
        DBDiscountSlot.confirmed_at.is_(None), DBDiscountSlot.reserved_at < now - RESERVATION))
    mine = (await db.execute(select(DBDiscountSlot).where(
        DBDiscountSlot.program == "founding", DBDiscountSlot.workspace_id == tenant_id))).scalar_one_or_none()
    if mine is not None:
        if mine.confirmed_at is not None:
            return False  # used once; it was lost with the earlier subscription
        mine.reserved_at = now
        return True
    taken = set((await db.execute(select(DBDiscountSlot.slot).where(DBDiscountSlot.program == "founding"))).scalars())
    for slot in range(1, limit + 1):
        if slot in taken:
            continue
        won = (await db.execute(insert(DBDiscountSlot).values(
            program="founding", slot=slot, workspace_id=tenant_id, reserved_at=now)
            .on_conflict_do_nothing(index_elements=["program", "slot"]).returning(DBDiscountSlot.id))).first()
        if won:
            return True
    return False


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

async def _row_for(db, provider: str, event: base.Event) -> DBSubscription | None:
    table = DBSubscription
    conditions = []
    if event.subscription_id:
        conditions.append(table.provider_subscription_id == event.subscription_id)
    if event.ref:
        conditions.append(table.id == event.ref)
    if event.customer_id:
        conditions.append(table.provider_customer_id == event.customer_id)
    for condition in conditions:
        row = (await db.execute(select(table).where(table.provider == provider, condition)
                                .order_by(table.created_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
        if row is not None:
            return row
    return None


async def apply_event(db, provider: str, event: base.Event) -> str:
    """"applied", "duplicate", "stale" (older than what is already applied) or "unknown" (not one of ours)."""
    first = (await db.execute(insert(DBBillingEvent).values(
        provider=provider, event_id=event.event_id, kind=event.kind, occurred_at=event.occurred_at,
        received_at=utcnow_naive()).on_conflict_do_nothing(index_elements=["provider", "event_id"])
        .returning(DBBillingEvent.id))).first()
    if not first:
        return "duplicate"
    row = await _row_for(db, provider, event)
    if row is None:
        await db.execute(delete(DBBillingEvent).where(DBBillingEvent.id == first[0]))  # a redelivery may find the row
        return "unknown"
    row.provider_subscription_id = row.provider_subscription_id or event.subscription_id
    row.provider_customer_id = row.provider_customer_id or event.customer_id
    if event.kind == "checkout":
        return "applied"
    now = event.occurred_at or utcnow_naive()
    if (row.last_event_at is not None and now < row.last_event_at) or row.status == "refunded":
        return "stale"  # nothing revives a refunded subscription
    row.last_event_at = now

    was = row.status
    if event.kind == "subscription":
        meaning = await _meaning(db, provider, event.items or [])
        if meaning:
            row.plan, row.users = meaning
        row.status = event.status or row.status
        row.period_start = event.period_start or row.period_start
        row.period_end = event.period_end or row.period_end
        row.ends_at = event.cancel_at
        row.failed_at = (row.failed_at or now) if row.status == "past_due" else None
    elif event.kind == "ended":
        row.ends_at = row.ends_at if row.ends_at and row.ends_at <= now else now
        row.status, row.failed_at = "canceled", None
    elif event.kind == "paid":
        row.failed_at = None
        row.status = "active" if row.status in ("past_due", "pending") else row.status
        from . import programs

        await programs.on_paid(db, row, now)
    elif event.kind == "payment_failed":
        row.failed_at = row.failed_at or now
        row.status = "past_due" if row.status == "active" else row.status
    elif event.kind == "refunded":
        row.status, row.ends_at = "refunded", now
        db.add(DBAuditLog(action="billing.alert", status_code=200, tenant_id=row.tenant_id, ts=utcnow_naive(),
                          details={"what": "a payment was refunded or disputed", "subscription": row.id}))
        await _tell_admins(db, row.tenant_id)

    if was == "pending" and row.status == "active":
        await _activated(db, row, now)
    await db.flush()
    await plan_state.apply(db, row.tenant_id)
    return "applied"


async def _buyer(db, row: DBSubscription) -> tuple[DBAccount | None, str]:
    buyer = (row.price or {}).get("buyer") or {}
    account = await db.get(DBAccount, buyer["account_id"]) if buyer.get("account_id") else None
    return (account if account is not None and account.email else None), buyer.get("locale", "en")


async def _activated(db, row: DBSubscription, now: datetime) -> None:
    slot = (await db.execute(select(DBDiscountSlot).where(
        DBDiscountSlot.program == "founding", DBDiscountSlot.workspace_id == row.tenant_id))).scalar_one_or_none()
    if slot is not None and row.discount_percent:
        slot.confirmed_at = slot.confirmed_at or now
    account, locale = await _buyer(db, row)
    if account is not None:
        mailer.queue(db, account.email, "purchase_confirmation", locale,
                     plan=pricing.load_catalog()["plans"][row.plan]["title"],
                     amount=f"{monthly_cents(row.price, row.users, row.discount_percent) / 100:.2f}",
                     currency=row.price["currency"])


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------

async def current_subscription(db, tenant_id: str, lock: bool = False) -> DBSubscription | None:
    query = select(DBSubscription).where(
        DBSubscription.tenant_id == tenant_id, DBSubscription.status.in_(("active", "past_due"))) \
        .order_by(DBSubscription.created_at.desc()).limit(1)
    return (await db.execute(query.with_for_update() if lock else query)).scalar_one_or_none()


async def change(db, row: DBSubscription, plan: str, users: int) -> str:
    """Moves to `plan` with `users`. A dearer bill starts at once ("now"); a cheaper one at renewal
    ("period_end")."""
    if plan == row.plan:
        price = dict(row.price)
    else:
        price = {**figures(plan, pricing.load_catalog()), "buyer": row.price.get("buyer")}
    price.pop("pending", None)
    dearer = monthly_cents(price, users, row.discount_percent) > monthly_cents(row.price, row.users, row.discount_percent)
    if not dearer and row.period_end is not None:
        row.price = {**row.price, "pending": {"plan": plan, "users": users}}
        return "period_end"
    items = await provider_items(db, row.provider, plan, price, users, row.discount_percent)
    await adapter(row.provider).change_items(row.provider_subscription_id, items, prorate=True)
    row.price = price  # plan and users follow with the provider's notification
    return "now"


async def apply_pending_changes(db, now: datetime) -> int:
    """Cheaper plans and fewer users take effect just before the renewal is billed."""
    done = 0
    rows = (await db.execute(select(DBSubscription).where(
        DBSubscription.status == "active", DBSubscription.period_end.is_not(None),
        DBSubscription.period_end <= now + timedelta(hours=2)))).scalars().all()
    for row in rows:
        pending = (row.price or {}).get("pending")
        if not pending:
            continue
        price = {**figures(pending["plan"], pricing.load_catalog()), "buyer": row.price.get("buyer")}
        items = await provider_items(db, row.provider, pending["plan"], price, pending["users"], row.discount_percent)
        await adapter(row.provider).change_items(row.provider_subscription_id, items, prorate=False)
        row.price = price
        done += 1
    return done


async def grow_for_new_member(db, tenant_id: str) -> bool:
    """An Enterprise workspace whose customer set a higher maximum buys one more user when the seats are full."""
    row = await current_subscription(db, tenant_id, lock=True)
    if row is None or row.status != "active" or row.plan != "enterprise" or not row.max_users:
        return False
    if await members(db, tenant_id) < row.users or row.users >= row.max_users:
        return False
    items = await provider_items(db, row.provider, row.plan, row.price, row.users + 1, row.discount_percent)
    await adapter(row.provider).change_items(row.provider_subscription_id, items, prorate=True)
    row.users += 1
    await db.flush()
    await plan_state.apply(db, tenant_id)
    return True


# ---------------------------------------------------------------------------
# Storage by use
# ---------------------------------------------------------------------------

async def extra_storage_cents(db, row: DBSubscription, last_day) -> tuple[int, int]:
    """(cents, GB over the included amount) for the period so far, from the daily snapshots."""
    gb_bytes = pricing.load_catalog()["gb_bytes"]
    average = await usage.average_gb(db, row.tenant_id, row.period_start.date(), last_day, gb_bytes)
    price = row.price
    over = max(0, average - price["storage_gb"] - price["storage_per_user_gb"] * row.users)
    return min(over * price["overage_cents_per_gb"], row.storage_cap_cents or 0), over


async def report_usage(db, now: datetime) -> int:
    """Puts each period's extra storage on the next bill, once."""
    reported = 0
    rows = (await db.execute(select(DBSubscription).where(
        DBSubscription.status == "active", DBSubscription.storage_cap_cents.is_not(None),
        DBSubscription.period_start.is_not(None), DBSubscription.period_end.is_not(None),
        DBSubscription.period_end <= now + timedelta(hours=36), DBSubscription.period_end > now))).scalars().all()
    for row in rows:
        cents, over = await extra_storage_cents(db, row, now.date())
        if not cents:
            continue
        key = f"usage:{row.id}:{row.period_end:%Y%m%d}"
        claim = (await db.execute(insert(DBBillingEvent).values(
            provider=row.provider, event_id=key, kind="usage", occurred_at=now, received_at=now,
            payload={"cents": cents, "gb": over}).on_conflict_do_nothing(index_elements=["provider", "event_id"])
            .returning(DBBillingEvent.id))).first()
        if not claim:
            continue
        try:
            await adapter(row.provider).charge_usage(
                customer_id=row.provider_customer_id, subscription_id=row.provider_subscription_id, cents=cents,
                currency=row.price["currency"], description=f"Extra storage, {over} GB", key=key)
        except base.BillingError:
            await db.execute(delete(DBBillingEvent).where(DBBillingEvent.id == claim[0]))
            continue
        reported += 1
    return reported


async def warn_storage(db, now: datetime) -> int:
    """One mail at 80% and one at 100% of what the plan can hold, per billing period."""
    sent = 0
    rows = (await db.execute(select(DBSubscription).where(DBSubscription.status == "active"))).scalars().all()
    for row in rows:
        state = await plan_state.compute(db, row.tenant_id, now=now)
        if state is None or not state.storage_limit:
            continue
        percent = await usage.used(db, row.tenant_id) * 100 // state.storage_limit
        level = 100 if percent >= 100 else 80 if percent >= 80 else 0
        period = f"{row.period_start or now:%Y%m%d}"
        warned = (row.price or {}).get("warned") or [None, 0]
        if not level or (warned[0] == period and warned[1] >= level):
            continue
        account, locale = await _buyer(db, row)
        if account is not None:
            tenant = await db.get(DBTenant, row.tenant_id)
            mailer.queue(db, account.email, "storage_warning", locale, percent=str(level), workspace=tenant.name)
            sent += 1
        row.price = {**row.price, "warned": [period, level]}
    return sent


async def hourly(db, now: datetime) -> None:
    if base.mode() == "off":
        return
    await apply_pending_changes(db, now)
    await report_usage(db, now)
    await warn_storage(db, now)


async def assert_can_start(db) -> None:
    """Live keys charge real money: refuse to start until the launch check has passed."""
    base.new_purchase_provider()
    if base.mode() == "live" and not ((await _book(db, "launch_check")) or {}).get("passed"):
        raise RuntimeError("AV_BILLING_MODE=live needs a passed `av owner launch-check`")


async def _tell_admins(db, tenant_id: str) -> None:
    if not mailer.configured():
        return
    tenant = await db.get(DBTenant, tenant_id)
    admins = (await db.execute(select(DBAccount).where(
        DBAccount.platform_role == "admin", DBAccount.email.is_not(None)))).scalars().all()
    for account in admins:
        mailer.queue(db, account.email, "payment_alert", account.locale, workspace=tenant.name)

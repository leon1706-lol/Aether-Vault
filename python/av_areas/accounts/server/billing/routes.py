"""`/api/billing`: checkout, changes to a subscription, and the providers' notifications."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from av_core import pricing
from av_areas.accounts.server import accounts
from av_server import authz, entitlements, plan_state, usage
from av_server.models import DBSubscription, DBTenant, utcnow_naive
from . import base, programs, service

router = APIRouter()


def _refuse(exc: base.BillingError):
    return accounts._fail(exc.status, exc.code, **exc.extra)


def _require_on() -> None:
    if base.mode() == "off":
        raise accounts._fail(409, "billing_off")


def _require_admin(request: Request) -> None:
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise accounts._fail(403, "scope_denied", required_scope="admin")


def _whole(value, field: str, minimum: int = 1, maximum: int = 100_000) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise accounts._fail(422, "invalid_field", field=field)
    return value


async def _subscription(db, tenant_id: str) -> DBSubscription:
    row = await service.current_subscription(db, tenant_id, lock=True)
    if row is None:
        raise accounts._fail(404, "no_subscription")
    return row


@router.get("/api/billing/status")
async def status(who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    _, session = who
    row = await service.current_subscription(db, session.tenant_id)
    state = await plan_state.compute(db, session.tenant_id)
    # A self-hosted workspace without a subscription or key still has the plan stored on it (a Cooperation).
    stored = entitlements.of((await db.get(DBTenant, session.tenant_id)).settings) or {}
    body = {"mode": base.mode(), "plan": state.plan if state else stored.get("plan"), "source": state.source if state else None,
            "access": state.access if state else None, "users": state.users if state else None,
            "stored_bytes": await usage.used(db, session.tenant_id),
            "storage_limit_bytes": state.storage_limit if state else None, "subscription": None}
    if row is not None:
        body["subscription"] = {
            "provider": row.provider, "plan": row.plan, "status": row.status, "users": row.users,
            "max_users": row.max_users, "discount_percent": row.discount_percent,
            "monthly_cents": service.monthly_cents(row.price, row.users, row.discount_percent),
            "currency": row.price["currency"], "storage_cap_cents": row.storage_cap_cents,
            "period_end": row.period_end.isoformat() if row.period_end else None,
            "ends_at": row.ends_at.isoformat() if row.ends_at else None, "pending": row.price.get("pending")}
    return body


@router.post("/api/billing/checkout")
async def checkout(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    """Returns the provider's checkout page. The plan changes only when the provider reports the payment."""
    _require_on()
    account, session = who
    _require_admin(request)
    accounts.require_verified(account)
    body = await accounts._body(request)
    catalog = pricing.load_catalog()
    plan = body.get("plan")
    if plan == "enterprise_plus":
        raise accounts._fail(409, "contact_us")
    if plan not in service.SUBSCRIBABLE:
        raise accounts._fail(422, "invalid_field", field="plan")
    buyer = body.get("buyer")
    country = str(body.get("country") or "").upper()
    if buyer not in ("company", "private"):
        raise accounts._fail(422, "invalid_field", field="buyer")
    if len(country) != 2 or not country.isalpha():
        raise accounts._fail(422, "invalid_field", field="country")
    company = None
    if buyer == "company":
        given = body.get("company")
        if not isinstance(given, dict) or not str(given.get("name") or "").strip():
            raise accounts._fail(422, "invalid_field", field="company.name")
        company = {"name": str(given["name"])[:200], "vat_id": str(given.get("vat_id") or "")[:40]}
    elif body.get("withdrawal_consent") is not True:
        # EU consumers: the service starts at once only with explicit consent after the withdrawal notice.
        raise accounts._fail(422, "withdrawal_consent_required")
    wanted = None if body.get("users") is None else _whole(body["users"], "users")
    if await service.current_subscription(db, session.tenant_id) is not None:
        raise accounts._fail(409, "already_subscribed", message="change the plan instead")
    try:
        have = await service.members(db, session.tenant_id)
        users = service.check_users(plan, wanted or max(have, 1), have, catalog)
        provider = base.new_purchase_provider()
        code = str(body.get("referral") or "").strip()
        if code:
            referrer = await programs.check_referral(db, code, account)
            await programs.remember_referral(db, code, referrer, account.id)
        percent = await service.discount_percent(db, session.tenant_id, plan, utcnow_naive())
        price = {**service.figures(plan, catalog),
                 "buyer": {"account_id": account.id, "locale": accounts._locale(body), "kind": buyer}}
        row = DBSubscription(tenant_id=session.tenant_id, provider=provider, plan=plan, status="pending", users=users,
                             price=price, discount_percent=percent, company=company, country=country)
        db.add(row)
        await db.flush()
        items = await service.provider_items(db, provider, plan, price, users, percent)
        back = f"{accounts.public_url()}/account"
        url = await service.adapter(provider).create_checkout(
            ref=row.id, items=items, email=account.email, company=buyer == "company",
            success_url=f"{back}?checkout=done", cancel_url=f"{back}?checkout=cancelled")
    except base.BillingError as exc:
        await db.rollback()
        raise _refuse(exc)
    net = service.monthly_cents(price, users, percent)
    accounts._audit(db, account.id, "billing.checkout", session.tenant_id, {"plan": plan, "users": users, "provider": provider})
    await db.commit()
    rate = catalog.get("vat_basis_points", {}).get(country)
    return {"url": url, "net_cents": net, "discount_percent": percent, "currency": price["currency"],
            "gross_cents": pricing.with_vat(net, rate) if buyer == "private" and rate is not None else None}


@router.post("/api/billing/portal")
async def portal(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    _require_on()
    account, session = who
    _require_admin(request)
    row = await _subscription(db, session.tenant_id)
    try:
        url = await service.adapter(row.provider).portal_url(
            row.provider_customer_id, row.provider_subscription_id, f"{accounts.public_url()}/account")
    except base.BillingError as exc:
        raise _refuse(exc)
    accounts._audit(db, account.id, "billing.portal", session.tenant_id)
    await db.commit()
    return {"url": url}


async def _change(request: Request, who, db, plan: str | None, users: int | None):
    _require_on()
    account, session = who
    _require_admin(request)
    body = await accounts._body(request)
    row = await _subscription(db, session.tenant_id)
    catalog = pricing.load_catalog()
    plan = plan or row.plan
    try:
        have = await service.members(db, session.tenant_id)
        # Another plan without a number bills the people who are in the workspace.
        users = service.check_users(plan, users or (row.users if plan == row.plan else max(have, 1)), have, catalog)
        if plan == row.plan == "enterprise":
            if users > row.users and body.get("confirm_cost") is not True:
                extra = (service.monthly_cents(row.price, users, row.discount_percent)
                         - service.monthly_cents(row.price, row.users, row.discount_percent))
                raise base.BillingError("cost_confirmation_required", extra_cents_per_month=extra,
                                        currency=row.price["currency"])
            if "max_users" in body:
                maximum = body["max_users"]
                row.max_users = None if maximum is None else _whole(maximum, "max_users", users)
        when = ("unchanged" if (plan, users) == (row.plan, row.users)
                else await service.change(db, row, plan, users))
    except base.BillingError as exc:
        await db.rollback()
        raise _refuse(exc)
    record = catalog["plans"][plan]
    room = (record["storage_gb"] + record["storage_per_user_gb"] * users) * catalog["gb_bytes"]
    over = max(0, await usage.used(db, session.tenant_id) - room)
    return {"plan": plan, "users": users, "when": when, "storage_over_included_bytes": over}


@router.post("/api/billing/users")
async def change_users(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    users = _whole((await accounts._body(request)).get("users"), "users")
    result = await _change(request, who, db, None, users)
    accounts._audit(db, who[0].id, "billing.users", who[1].tenant_id, result)
    await db.commit()
    return result


@router.post("/api/billing/plan")
async def change_plan(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    body = await accounts._body(request)
    plan = body.get("plan")
    if plan not in service.SUBSCRIBABLE:
        raise accounts._fail(422, "invalid_field", field="plan")
    users = None if body.get("users") is None else _whole(body["users"], "users")
    result = await _change(request, who, db, plan, users)
    accounts._audit(db, who[0].id, "billing.plan", who[1].tenant_id, result)
    await db.commit()
    return result


@router.post("/api/billing/cancel")
async def cancel(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    """At the end of the paid month."""
    _require_on()
    account, session = who
    _require_admin(request)
    row = await _subscription(db, session.tenant_id)
    try:
        await service.adapter(row.provider).cancel(row.provider_subscription_id)
    except base.BillingError as exc:
        raise _refuse(exc)
    row.ends_at = row.period_end
    accounts._audit(db, account.id, "billing.cancel", session.tenant_id)
    await db.commit()
    plan_state.forget(session.tenant_id)
    return {"ends_at": row.ends_at.isoformat() if row.ends_at else None}


@router.post("/api/billing/storage-limit")
async def storage_limit(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    """The customer's agreement to pay for extra storage, with a monthly maximum; null withdraws it."""
    _require_on()
    account, session = who
    _require_admin(request)
    cents = (await accounts._body(request)).get("cents")
    if cents is not None:
        cents = _whole(cents, "cents", 0, 10_000_000)
    row = await _subscription(db, session.tenant_id)
    row.storage_cap_cents = cents or None
    accounts._audit(db, account.id, "billing.storage_limit", session.tenant_id, {"cents": cents})
    await db.commit()
    plan_state.forget(session.tenant_id)
    return {"storage_cap_cents": row.storage_cap_cents}


@router.post("/api/billing/webhook/{provider}")
async def webhook(provider: str, request: Request, db=Depends(accounts.platform_db)):
    """Signed by the provider; works whenever its secret is configured, whichever provider takes new purchases."""
    _require_on()
    try:
        adapter = service.adapter(provider)
        payload = adapter.verify_webhook(request.headers, await request.body())
        event = await adapter.parse_event(payload)
        if event is None:
            return {"result": "ignored"}
        result = await service.apply_event(db, provider, event)
    except base.BillingError as exc:
        await db.rollback()
        raise _refuse(exc)
    except (KeyError, ValueError, TypeError):
        await db.rollback()
        raise accounts._fail(400, "bad_payload")
    accounts._audit(db, None, "billing.webhook", None, {"provider": provider, "kind": event.kind, "result": result})
    await db.commit()
    return {"result": result}

"""Referral, academic and startup programs, and requests for paid services."""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, or_, select

from av_core import pricing
from av_areas.accounts.server import accounts
from av_server import mailer, plan_state
from av_server.models import (DBAccount, DBDevice, DBDiscount, DBDiscountSlot, DBReferral, DBSubscription, DBSupportMessage,
                      DBSupportTicket, utcnow_naive)
from av_areas.accounts.server.support import business_due
from . import base, service

router = APIRouter()
YEAR = timedelta(days=365)


# ---------------------------------------------------------------------------
# Discounts on a running subscription
# ---------------------------------------------------------------------------

async def fits(db, tenant_id: str, program: str) -> bool:
    limit = pricing.load_catalog()["discounts"].get(program, {}).get("max_users")
    return limit is None or await service.members(db, tenant_id) <= limit


async def sync_discount(db, tenant_id: str, now: datetime, removed: bool = False) -> bool:
    """Makes the next invoice carry the discount the workspace holds today: a program may have ended or started."""
    if base.mode() == "off":
        return False
    row = await service.current_subscription(db, tenant_id, lock=True)
    if row is None or row.status != "active":
        return False
    grants = (await db.execute(select(DBDiscount).where(DBDiscount.tenant_id == tenant_id))).scalars().all()
    if not grants and not removed:
        return False
    catalog = pricing.load_catalog()["discounts"]
    target = 0
    for grant in grants:
        if grant.starts_at <= now and (grant.ends_at is None or grant.ends_at > now) \
                and row.plan in catalog.get(grant.program, {}).get("plans", [row.plan]) \
                and await fits(db, tenant_id, grant.program):
            target = max(target, grant.percent)
    founder = (await db.execute(select(DBDiscountSlot.id).where(
        DBDiscountSlot.program == "founding", DBDiscountSlot.workspace_id == tenant_id,
        DBDiscountSlot.confirmed_at.is_not(None)))).first()
    if founder and row.plan in catalog["founding"]["plans"]:
        target = max(target, catalog["founding"]["percent"])
    if target == row.discount_percent:
        return False
    items = await service.provider_items(db, row.provider, row.plan, row.price, row.users, target)
    await service.adapter(row.provider).change_items(row.provider_subscription_id, items, prorate=False)
    row.discount_percent = target
    return True


# ---------------------------------------------------------------------------
# Referrals
# ---------------------------------------------------------------------------

def _mailbox(email: str) -> str:
    local, _, domain = email.lower().partition("@")
    return f"{local.split('+')[0]}@{domain}"


async def _devices(db, account_id: str) -> set[str]:
    rows = (await db.execute(select(DBDevice.machine_hash, DBDevice.mac_hash).where(
        DBDevice.account_id == account_id))).all()
    return {value for row in rows for value in row if value}


async def check_referral(db, code: str, friend: DBAccount) -> str:
    """The referrer's account id, or a refusal: unknown code, own code, same person or an earlier customer."""
    referrer_id = (await db.execute(select(DBReferral.referrer_account_id).where(
        DBReferral.code == code).limit(1))).scalar_one_or_none()
    referrer = await db.get(DBAccount, referrer_id) if referrer_id else None
    if referrer is None:
        raise accounts._fail(422, "invalid_field", field="referral")
    if (referrer.id == friend.id or _mailbox(referrer.email or "") == _mailbox(friend.email or "")
            or await _devices(db, referrer.id) & await _devices(db, friend.id)):
        raise accounts._fail(409, "referral_not_for_yourself")
    mine = (await db.execute(select(DBReferral).where(DBReferral.friend_account_id == friend.id))).scalar_one_or_none()
    if mine is not None and mine.rewarded_at is not None:
        raise accounts._fail(409, "referral_already_used")
    return referrer.id


async def remember_referral(db, code: str, referrer_id: str, friend_id: str) -> None:
    row = (await db.execute(select(DBReferral).where(DBReferral.friend_account_id == friend_id))).scalar_one_or_none()
    if row is None:
        row = DBReferral(friend_account_id=friend_id, code=code, referrer_account_id=referrer_id)
        db.add(row)
    row.code, row.referrer_account_id = code, referrer_id


def _bought_by(account_id: str):
    return DBSubscription.price["buyer"]["account_id"].as_string() == account_id


async def on_paid(db, row: DBSubscription, now: datetime) -> None:
    """The friend's first paid invoice earns one free month for both."""
    friend_id = ((row.price or {}).get("buyer") or {}).get("account_id")
    referral = (await db.execute(select(DBReferral).where(
        DBReferral.friend_account_id == friend_id, DBReferral.rewarded_at.is_(None)))).scalar_one_or_none() \
        if friend_id else None
    rules = pricing.load_catalog()["discounts"]["referral"]
    if referral is None or row.plan not in rules["plans"]:
        return
    same_payer = row.provider_customer_id and (await db.execute(select(DBSubscription.id).where(
        _bought_by(referral.referrer_account_id),
        DBSubscription.provider_customer_id == row.provider_customer_id).limit(1))).first()
    if same_payer:
        return
    earned = (await db.execute(select(func.count()).select_from(DBReferral).where(
        DBReferral.referrer_account_id == referral.referrer_account_id,
        DBReferral.rewarded_at > now - YEAR))).scalar_one()
    referral.rewarded_at = now
    if earned >= rules["per_year"]:
        referral.referrer_applied_at = now  # the friend still gets theirs; the referrer has had this year's share


async def apply_free_months(db, now: datetime) -> int:
    """One free month per subscription and billing period; the rest wait for the next one."""
    if base.mode() == "off":
        return 0
    done = 0
    waiting = (await db.execute(select(DBReferral).where(
        DBReferral.rewarded_at.is_not(None),
        or_(DBReferral.referrer_applied_at.is_(None), DBReferral.friend_applied_at.is_(None)))
        .order_by(DBReferral.rewarded_at))).scalars().all()
    for referral in waiting:
        for side, account_id in (("referrer", referral.referrer_account_id), ("friend", referral.friend_account_id)):
            if getattr(referral, f"{side}_applied_at") is not None:
                continue
            row = (await db.execute(select(DBSubscription).where(_bought_by(account_id),
                                                                 DBSubscription.status == "active")
                                    .order_by(DBSubscription.created_at.desc()).limit(1))).scalar_one_or_none()
            if row is None or row.provider_subscription_id is None:
                continue
            since = row.period_start or now - timedelta(days=30)
            busy = (await db.execute(select(DBReferral.id).where(or_(
                (DBReferral.referrer_account_id == account_id) & (DBReferral.referrer_applied_at >= since),
                (DBReferral.friend_account_id == account_id) & (DBReferral.friend_applied_at >= since))).limit(1))).first()
            if busy:
                continue
            try:
                await service.adapter(row.provider).free_month(row.provider_subscription_id,
                                                               f"{referral.id}:{side}")
            except base.BillingError:
                continue
            setattr(referral, f"{side}_applied_at", now)
            await db.flush()
            done += 1
    return done


async def hourly(db, now: datetime) -> None:
    for tenant_id in (await db.execute(select(DBDiscount.tenant_id).distinct())).scalars().all():
        try:
            await sync_discount(db, tenant_id, now)
        except base.BillingError:
            continue  # the next run tries again
    await apply_free_months(db, now)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

async def _request_ticket(db, tenant_id: str, account: DBAccount, subject: str, text: str) -> str:
    """A request a person has to answer: a support ticket, and a mail to the administrators."""
    state = await plan_state.compute(db, tenant_id, account.platform_role)
    plan = state.plan if state else "private"
    days = pricing.load_catalog()["plans"][plan]["support_business_days"]
    now = utcnow_naive()
    ticket = DBSupportTicket(tenant_id=tenant_id, created_by=account.email, subject=subject, plan=plan,
                             status="open", created_at=now, updated_at=now,
                             due_at=None if days is None else business_due(now, days))
    db.add(ticket)
    await db.flush()
    db.add(DBSupportMessage(tenant_id=tenant_id, ticket_id=ticket.id, author=account.email, body=text))
    if mailer.configured():
        for admin in (await db.execute(select(DBAccount).where(
                DBAccount.platform_role == "admin", DBAccount.email.is_not(None)))).scalars().all():
            mailer.queue(db, admin.email, "alert", admin.locale, name="request", text=subject)
    return ticket.id


def _academic_domain(email: str) -> bool:
    """Against the operator's own list (`AV_ACADEMIC_DOMAINS_FILE`): none ships, for want of a clear license."""
    path = os.environ.get("AV_ACADEMIC_DOMAINS_FILE", "").strip()
    if not path:
        return False
    try:
        known = {line.strip().lower() for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()}
    except OSError:
        return False
    parts = email.rpartition("@")[2].lower().split(".")
    return any(".".join(parts[i:]) in known for i in range(len(parts)))


def _signed_in_admin(request: Request, who):
    from .routes import _require_admin

    account, session = who
    _require_admin(request)
    accounts.require_verified(account)
    return account, session.tenant_id


@router.get("/api/billing/referral")
async def referral(who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    account, _ = who
    accounts.require_verified(account)
    code = (await db.execute(select(DBReferral.code).where(
        DBReferral.referrer_account_id == account.id, DBReferral.friend_account_id.is_(None)).limit(1))) \
        .scalar_one_or_none()
    if code is None:
        code = secrets.token_urlsafe(9)
        db.add(DBReferral(code=code, referrer_account_id=account.id))
        await db.commit()
    rows = (await db.execute(select(DBReferral.rewarded_at, DBReferral.referrer_applied_at).where(
        DBReferral.referrer_account_id == account.id, DBReferral.friend_account_id.is_not(None)))).all()
    return {"code": code, "invited": len(rows), "paid": sum(1 for paid, _ in rows if paid),
            "waiting": sum(1 for paid, used in rows if paid and not used),
            "per_year": pricing.load_catalog()["discounts"]["referral"]["per_year"]}


@router.post("/api/billing/programs")
async def apply_for_program(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    account, tenant_id = _signed_in_admin(request, who)
    body = await accounts._body(request)
    program = body.get("program")
    if program not in ("academic", "startup"):
        raise accounts._fail(422, "invalid_field", field="program")
    note = str(body.get("note") or "")[:4000]
    rules = pricing.load_catalog()["discounts"][program]
    now = utcnow_naive()
    held = (await db.execute(select(DBDiscount.id).where(
        DBDiscount.tenant_id == tenant_id, DBDiscount.program == program,
        or_(DBDiscount.ends_at.is_(None), DBDiscount.ends_at > now + timedelta(days=30))))).first()
    if held:
        raise accounts._fail(409, "already_granted")
    if not await fits(db, tenant_id, program):
        raise accounts._fail(409, "too_many_users", max_users=rules["max_users"])
    if program == "academic" and _academic_domain(account.email):
        db.add(DBDiscount(tenant_id=tenant_id, program=program, percent=rules["percent"], starts_at=now,
                          ends_at=now + YEAR, approved_by="academic-list"))
        accounts._audit(db, account.id, "billing.program_granted", tenant_id, {"program": program})
        await db.flush()
        await sync_discount(db, tenant_id, now)
        await db.commit()
        return {"granted": True, "percent": rules["percent"]}
    ticket = await _request_ticket(db, tenant_id, account, f"{program.title()} program", note or "Please review.")
    accounts._audit(db, account.id, "billing.program_requested", tenant_id, {"program": program})
    await db.commit()
    return {"granted": False, "ticket": ticket}


@router.post("/api/billing/services")
async def request_service(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    """Services are invoiced by hand; this only records the request."""
    account, tenant_id = _signed_in_admin(request, who)
    body = await accounts._body(request)
    services = pricing.load_catalog()["services"]
    wanted = body.get("service")
    if wanted not in services:
        raise accounts._fail(422, "invalid_field", field="service")
    note = str(body.get("note") or "")[:4000]
    state = await plan_state.compute(db, tenant_id, account.platform_role)
    free = False
    if wanted == "onboarding" and state and state.plan in ("enterprise", "enterprise_plus"):
        free = (await db.execute(select(DBSupportTicket.id).where(
            DBSupportTicket.tenant_id == tenant_id, DBSupportTicket.subject.like("Service: onboarding%")))).first() is None
    price = 0 if free else services[wanted]["base"]
    subject = f"Service: {wanted} ({price // 100} EUR plus VAT)"
    ticket = await _request_ticket(db, tenant_id, account, subject, note or "Please get in touch.")
    accounts._audit(db, account.id, "billing.service_requested", tenant_id, {"service": wanted})
    await db.commit()
    return {"ticket": ticket, "net_cents": price}

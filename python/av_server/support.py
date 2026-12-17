"""Support tickets for paid plans, answered inside the app, and the customer's time-limited permission for staff
to read workspace content."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update

from . import access, accounts, authz, mailer, plan_state, pricing
from .models import (DBAccount, DBAuditLog, DBSupportGrant, DBSupportMessage, DBSupportTicket,
                     DEFAULT_TENANT_ID, utcnow_naive)

router = APIRouter()
GRANT_HOURS = (1, 24, 72)
MAX_BODY = 20_000
MAX_ATTACHMENT = 200_000
_developer = Depends(access.require_platform("developer"))


def business_due(start: datetime, days: int) -> datetime:
    """`days` business days later (Saturdays and Sundays do not count)."""
    due = start
    while days > 0:
        due += timedelta(days=1)
        if due.weekday() < 5:
            days -= 1
    return due


def _caller(request: Request) -> tuple[str, str]:
    """(workspace, who) of a signed-in caller."""
    principal = getattr(request.state, "principal", None)
    if principal is None or principal.username in (None, "anonymous"):
        raise accounts._fail(401, "sign_in_required")
    return principal.tenant_id or DEFAULT_TENANT_ID, principal.username


def _require_admin_scope(request: Request) -> None:
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise accounts._fail(403, "scope_denied", required_scope="admin")


def _audit(db, username: str, action: str, tenant_id: str, details: dict | None = None) -> None:
    db.add(DBAuditLog(username=username, action=action, details=details, status_code=200, tenant_id=tenant_id,
                      ts=utcnow_naive()))


def _ticket_out(row: DBSupportTicket) -> dict:
    return {"id": row.id, "subject": row.subject, "plan": row.plan, "status": row.status,
            "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat(),
            "due_at": row.due_at.isoformat() if row.due_at else None}


async def _messages(db, ticket_id: str) -> list[dict]:
    rows = (await db.execute(select(DBSupportMessage).where(DBSupportMessage.ticket_id == ticket_id)
                             .order_by(DBSupportMessage.created_at, DBSupportMessage.id))).scalars().all()
    return [{"from_staff": m.from_staff, "author": "support" if m.from_staff else m.author, "body": m.body,
             "attachment": m.attachment, "created_at": m.created_at.isoformat()} for m in rows]


async def _own_ticket(db, ticket_id: str, tenant_id: str) -> DBSupportTicket:
    row = await db.get(DBSupportTicket, ticket_id)
    if row is None or row.tenant_id != tenant_id:
        raise accounts._fail(404, "not_found")
    return row


def _attachment(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or len(json.dumps(value)) > MAX_ATTACHMENT:
        raise accounts._fail(422, "invalid_field", field="attachment")
    return value


@router.get("/api/support/tickets")
async def list_tickets(request: Request, db=Depends(accounts.system_db)):
    tenant_id, _ = _caller(request)
    rows = (await db.execute(select(DBSupportTicket).where(DBSupportTicket.tenant_id == tenant_id)
                             .order_by(DBSupportTicket.updated_at.desc()))).scalars().all()
    return [_ticket_out(row) for row in rows]


@router.post("/api/support/tickets")
async def create_ticket(request: Request, db=Depends(accounts.system_db)):
    tenant_id, who = _caller(request)
    body = await accounts._body(request)
    subject = accounts._text(body, "subject", limit=200)
    text = accounts._text(body, "body", limit=MAX_BODY)
    attachment = _attachment(body.get("attachment"))
    state = await plan_state.compute(db, tenant_id, request.state.principal.platform_role)
    if state is None or not pricing.is_paid(state.plan):
        raise accounts._fail(403, "support_is_for_paid_plans",
                             message="Support tickets come with paid plans; use GitHub Discussions.")
    days = pricing.load_catalog()["plans"][state.plan]["support_business_days"]
    now = utcnow_naive()
    row = DBSupportTicket(tenant_id=tenant_id, created_by=who, subject=subject, plan=state.plan, status="open",
                          created_at=now, updated_at=now, due_at=None if days is None else business_due(now, days))
    db.add(row)
    await db.flush()
    db.add(DBSupportMessage(tenant_id=tenant_id, ticket_id=row.id, author=who, body=text, attachment=attachment))
    _audit(db, who, "support.ticket_created", tenant_id, {"ticket_id": row.id})
    await db.commit()
    return _ticket_out(row)


@router.get("/api/support/tickets/{ticket_id}")
async def show_ticket(ticket_id: str, request: Request, db=Depends(accounts.system_db)):
    tenant_id, _ = _caller(request)
    row = await _own_ticket(db, ticket_id, tenant_id)
    return {**_ticket_out(row), "messages": await _messages(db, row.id)}


@router.post("/api/support/tickets/{ticket_id}/reply")
async def reply(ticket_id: str, request: Request, db=Depends(accounts.system_db)):
    tenant_id, who = _caller(request)
    body = await accounts._body(request)
    text = accounts._text(body, "body", limit=MAX_BODY)
    row = await _own_ticket(db, ticket_id, tenant_id)
    db.add(DBSupportMessage(tenant_id=tenant_id, ticket_id=row.id, author=who, body=text,
                            attachment=_attachment(body.get("attachment"))))
    row.status, row.closed_at, row.updated_at = "open", None, utcnow_naive()
    _audit(db, who, "support.ticket_reply", tenant_id, {"ticket_id": row.id})
    await db.commit()
    return _ticket_out(row)


@router.post("/api/support/tickets/{ticket_id}/close")
async def close(ticket_id: str, request: Request, db=Depends(accounts.system_db)):
    tenant_id, who = _caller(request)
    row = await _own_ticket(db, ticket_id, tenant_id)
    row.status, row.closed_at = "closed", utcnow_naive()
    _audit(db, who, "support.ticket_closed", tenant_id, {"ticket_id": row.id})
    await db.commit()
    return _ticket_out(row)


# ---------------------------------------------------------------------------
# Permission to read content
# ---------------------------------------------------------------------------

async def _active_grant(db, tenant_id: str) -> DBSupportGrant | None:
    return (await db.execute(select(DBSupportGrant).where(
        DBSupportGrant.tenant_id == tenant_id, DBSupportGrant.revoked_at.is_(None),
        DBSupportGrant.expires_at > utcnow_naive()).order_by(DBSupportGrant.expires_at.desc())
        .limit(1))).scalar_one_or_none()


@router.get("/api/support/grant")
async def grant_status(request: Request, db=Depends(accounts.system_db)):
    tenant_id, _ = _caller(request)
    row = await _active_grant(db, tenant_id)
    return {"expires_at": row.expires_at.isoformat() if row else None}


@router.post("/api/support/grant")
async def grant(request: Request, db=Depends(accounts.system_db)):
    tenant_id, who = _caller(request)
    _require_admin_scope(request)
    hours = (await accounts._body(request)).get("hours")
    if hours not in GRANT_HOURS:
        raise accounts._fail(422, "invalid_field", field="hours", allowed=list(GRANT_HOURS))
    row = DBSupportGrant(tenant_id=tenant_id, granted_by=who, expires_at=utcnow_naive() + timedelta(hours=hours))
    db.add(row)
    _audit(db, who, "support.access_granted", tenant_id, {"hours": hours})
    await db.commit()
    return {"expires_at": row.expires_at.isoformat()}


@router.delete("/api/support/grant")
async def revoke_grant(request: Request, db=Depends(accounts.system_db)):
    tenant_id, who = _caller(request)
    _require_admin_scope(request)
    await db.execute(update(DBSupportGrant).where(
        DBSupportGrant.tenant_id == tenant_id, DBSupportGrant.revoked_at.is_(None))
        .values(revoked_at=utcnow_naive()))
    _audit(db, who, "support.access_revoked", tenant_id)
    await db.commit()
    return {"expires_at": None}


# ---------------------------------------------------------------------------
# Staff side
# ---------------------------------------------------------------------------

async def _ticket(db, ticket_id: str) -> DBSupportTicket:
    row = await db.get(DBSupportTicket, ticket_id)
    if row is None:
        raise accounts._fail(404, "not_found")
    return row


@router.get("/api/platform/tickets", dependencies=[_developer])
async def all_tickets(status: str = "", db=Depends(accounts.system_db)):
    query = select(DBSupportTicket).order_by(DBSupportTicket.due_at.asc().nulls_last()).limit(500)
    if status:
        query = query.where(DBSupportTicket.status == status)
    rows = (await db.execute(query)).scalars().all()
    return [{**_ticket_out(row), "workspace": row.tenant_id} for row in rows]


@router.get("/api/platform/tickets/{ticket_id}", dependencies=[_developer])
async def staff_show(ticket_id: str, db=Depends(accounts.system_db)):
    row = await _ticket(db, ticket_id)
    return {**_ticket_out(row), "workspace": row.tenant_id, "messages": await _messages(db, row.id)}


@router.post("/api/platform/tickets/{ticket_id}/reply", dependencies=[_developer])
async def staff_reply(ticket_id: str, request: Request, db=Depends(accounts.system_db)):
    """The answer lives in the app; the customer gets a mail that says it is there."""
    body = await accounts._body(request)
    text = accounts._text(body, "body", limit=MAX_BODY)
    row = await _ticket(db, ticket_id)
    _, who = _caller(request)
    db.add(DBSupportMessage(tenant_id=row.tenant_id, ticket_id=row.id, author=who, from_staff=True, body=text))
    row.status, row.updated_at = "closed" if body.get("close") is True else "answered", utcnow_naive()
    account = await _requester(db, row)
    if account is not None and mailer.configured():
        mailer.queue(db, account.email, "support_reply", account.locale, subject=row.subject,
                     link=f"{accounts.public_url()}/account?ticket={row.id}")
    _audit(db, f"staff:{who}", "support.staff_reply", row.tenant_id, {"ticket_id": row.id})
    await db.commit()
    return _ticket_out(row)


async def _requester(db, row: DBSupportTicket) -> DBAccount | None:
    from .models import DBUser

    account_id = (await db.execute(select(DBUser.account_id).where(
        DBUser.tenant_id == row.tenant_id, DBUser.username == row.created_by))).scalar_one_or_none()
    account = await db.get(DBAccount, account_id) if account_id else None
    return account if account is not None and account.email else None

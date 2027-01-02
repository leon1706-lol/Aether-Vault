"""`/api/platform`: what the owner and staff may see and do, and the owner-key sign-in.

Developers see accounts, usage and tickets with masked addresses; changing anything, money and roles need the
`admin` platform role. Customer content is only readable while the customer's support grant is active. Every
action is written to the audit log of the workspace it affects, so the customer sees it."""
from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, func, or_, select, update

from av_server.audit import audit as write_audit
from av_core import pricing
from av_core import passwords
from av_areas.accounts.server import accounts
from av_server import access, edition, identity, mailer, plan_state
from av_areas.accounts.server.billing import base as billing_base
from av_areas.accounts.server.billing import programs
from av_areas.accounts.server.billing import service as billing_service
from av_server.models import (DBAccount, DBAuditLog, DBCommit, DBDevice, DBDiscount, DBEmailOutbox, DBEmailToken, DBJobRun,
                     DBLicense, DBOwnerKey, DBOwnerKeyReset, DBProject, DBSubscription, DBSupportGrant,
                     DBSupportTicket, DBTenant, DBTenantUsage, DBTrial, DBUser, DEFAULT_TENANT_ID, utcnow_naive)

router = APIRouter()
ROLES = ("developer", "admin")
MIN_KEY_LENGTH = 8
MAX_KEY_TRIES = 5
LOCK_FOR = timedelta(minutes=15)
_developer = Depends(access.require_platform("developer"))
_admin = Depends(access.require_platform("admin"))


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value and value[0] + "***"
    local, _, domain = value.partition("@")
    host, dot, ending = domain.rpartition(".")
    return f"{local[:1]}***@{host[:1]}***{dot}{ending}"


def _actor(request: Request) -> str:
    principal = getattr(request.state, "principal", None)
    return principal.username if principal and principal.username else "operator"


def _sees_addresses(request: Request) -> bool:
    principal = getattr(request.state, "principal", None)
    if principal is not None and principal.platform_role == "developer":
        return False
    return True


def _audit(db, request: Request, action: str, tenant_id: str | None, details: dict | None = None) -> None:
    write_audit(db, f"staff:{_actor(request)}", action, tenant_id or DEFAULT_TENANT_ID, details)


async def _workspace_of(db, account_id: str) -> str | None:
    found = await accounts.memberships(db, account_id)
    return found[0][1].id if found else None


# ---------------------------------------------------------------------------
# The owner key
# ---------------------------------------------------------------------------

async def set_owner_key(db, account: DBAccount, key_hash: str) -> None:
    """The one active key of an admin; the previous one and every session of the account end."""
    await db.execute(update(DBOwnerKey).where(DBOwnerKey.account_id == account.id, DBOwnerKey.revoked_at.is_(None))
                     .values(revoked_at=utcnow_naive()))
    db.add(DBOwnerKey(account_id=account.id, key_hash=key_hash))
    await accounts._end_sessions(db, account.id)


async def _admin_by_email(db, email: str) -> DBAccount | None:
    return (await db.execute(select(DBAccount).where(
        DBAccount.email == email, DBAccount.platform_role == "admin",
        DBAccount.suspended_at.is_(None)))).scalar_one_or_none()


async def _key_of(db, account_id: str) -> DBOwnerKey | None:
    return (await db.execute(select(DBOwnerKey).where(
        DBOwnerKey.account_id == account_id, DBOwnerKey.revoked_at.is_(None)).with_for_update())).scalar_one_or_none()


def _failed(row: DBOwnerKey) -> None:
    row.failed_attempts += 1
    if row.failed_attempts >= MAX_KEY_TRIES:
        row.failed_attempts, row.locked_until = 0, utcnow_naive() + LOCK_FOR


async def _known_device(db, account_id: str, hashes: list[str]) -> DBDevice | None:
    if not hashes:
        return None
    return (await db.execute(select(DBDevice).where(
        DBDevice.account_id == account_id, DBDevice.owner_trusted_at.is_not(None),
        or_(DBDevice.machine_hash.in_(hashes), DBDevice.mac_hash.in_(hashes))).limit(1))).scalar_one_or_none()


@router.post("/api/account/owner-login")
async def owner_login(request: Request, db=Depends(accounts.platform_db)):
    """The admin key: at once on a known device; a new one also needs the code mailed to the owner."""
    body = await accounts._body(request)
    email = accounts._email(body)
    key = accounts._text(body, "key", limit=200)
    accounts._throttle(email)
    account = await _admin_by_email(db, email)
    row = await _key_of(db, account.id) if account else None
    now = utcnow_naive()
    if row is not None and row.locked_until and row.locked_until > now:
        raise accounts._fail(429, "owner_key_locked", retry_after=int((row.locked_until - now).total_seconds()) + 1)
    if not await passwords.verify_async(key, row.key_hash if row else None) or account is None:
        if row is not None:
            _failed(row)
        accounts._audit(db, account.id if account else None, "owner.login_failed", status_code=401)
        await db.commit()
        raise accounts._fail(401, "invalid_credentials")

    hashes = [str(body[name]) for name in ("machine_hash", "mac_hash") if body.get(name)]
    device = await _known_device(db, account.id, hashes)
    if device is None:
        if not hashes:
            raise accounts._fail(422, "device_required")
        code = str(body.get("code") or "")
        if not code:
            if not mailer.configured():
                raise accounts._fail(503, "email_not_configured")
            code = f"{secrets.randbelow(1_000_000):06d}"
            db.add(DBEmailToken(token_hash=identity.hash_token(f"{account.id}:{code}"), account_id=account.id,
                                email=email, purpose="owner_device", expires_at=now + timedelta(minutes=10)))
            mailer.queue(db, email, "owner_device", account.locale, code=code)
            accounts._audit(db, account.id, "owner.device_code_sent", status_code=401)
            await db.commit()
            raise accounts._fail(401, "device_code_required")
        try:
            await accounts._take_token(db, f"{account.id}:{code}", "owner_device")
        except Exception:
            _failed(row)
            accounts._audit(db, account.id, "owner.login_failed", status_code=401)
            await db.commit()
            raise accounts._fail(401, "invalid_device_code")
        await accounts._check_totp(account, body.get("totp"))
        db.add(DBDevice(account_id=account.id, machine_hash=body.get("machine_hash"), mac_hash=body.get("mac_hash"),
                        owner_trusted_at=now))
    else:
        device.last_seen_at = now
    row.failed_attempts, row.locked_until = 0, None
    tokens = await accounts.sign_in(db, account, request)
    accounts._audit(db, account.id, "owner.login", tokens["workspace"])
    await db.commit()
    return {**tokens, "two_step_setup_required": edition.is_cloud() and account.totp_enabled_at is None}


@router.post("/api/account/owner-reset/request")
async def owner_reset_request(request: Request, db=Depends(accounts.platform_db)):
    """Mails a code and an approval link. The answer is the same whether or not the address is the owner's."""
    body = await accounts._body(request)
    email = accounts._email(body)
    accounts._throttle(email)
    if not mailer.configured():
        raise accounts._fail(503, "email_not_configured")
    account = await _admin_by_email(db, email)
    reset_id = secrets.token_hex(16)
    if account is not None:
        code = f"{secrets.randbelow(1_000_000):06d}"
        db.add(DBOwnerKeyReset(id=reset_id, account_id=account.id, code_hash=identity.hash_token(code),
                               expires_at=utcnow_naive() + timedelta(minutes=15)))
        link = accounts._issue_token(db, "owner_reset", email, account.id, {"reset_id": reset_id})
        mailer.queue(db, email, "owner_reset", account.locale, code=code, link=accounts._link("owner_reset", link),
                     address=request.client.host if request.client else "unknown")
    accounts._audit(db, account.id if account else None, "owner.reset_requested")
    await db.commit()
    return {"reset_id": reset_id}


async def approve_reset(db, token: str) -> None:
    """The button in the mail."""
    row = await accounts._take_token(db, token, "owner_reset")
    await db.execute(update(DBOwnerKeyReset).where(DBOwnerKeyReset.id == row.payload["reset_id"])
                     .values(approved_at=utcnow_naive()))
    accounts._audit(db, row.account_id, "owner.reset_approved")
    await db.commit()


@router.post("/api/account/owner-reset/finish")
async def owner_reset_finish(request: Request, db=Depends(accounts.platform_db)):
    body = await accounts._body(request)
    reset_id = accounts._text(body, "reset_id", limit=64)
    new_key = accounts._text(body, "new_key", limit=200)
    if len(new_key) < MIN_KEY_LENGTH:
        raise accounts._fail(422, "invalid_field", field="new_key")
    accounts._throttle(reset_id)
    reset = (await db.execute(select(DBOwnerKeyReset).where(
        DBOwnerKeyReset.id == reset_id, DBOwnerKeyReset.used_at.is_(None),
        DBOwnerKeyReset.expires_at > utcnow_naive()).with_for_update())).scalar_one_or_none()
    if reset is None or reset.attempts >= MAX_KEY_TRIES:
        raise accounts._fail(400, "invalid_or_expired_token")
    code = str(body.get("code") or "")
    if not (reset.approved_at or (code and identity.hash_token(code) == reset.code_hash)):
        if code:
            reset.attempts += 1
            accounts._audit(db, reset.account_id, "owner.reset_failed", status_code=401)
            await db.commit()
        raise accounts._fail(401, "approval_required")
    account = await db.get(DBAccount, reset.account_id)
    reset.used_at = utcnow_naive()
    await set_owner_key(db, account, await passwords.hash_async(new_key))
    accounts._audit(db, account.id, "owner.key_reset", await _workspace_of(db, account.id))
    await db.commit()
    return {"status": "reset"}


# ---------------------------------------------------------------------------
# Staff
# ---------------------------------------------------------------------------

async def _admins(db) -> set[str]:
    return set((await db.execute(select(DBAccount.id).where(
        DBAccount.platform_role == "admin", DBAccount.suspended_at.is_(None)).with_for_update())).scalars())


async def _by_email(db, email: str) -> DBAccount:
    account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
    if account is None:
        raise accounts._fail(404, "not_found")
    return account


@router.get("/api/platform/staff", dependencies=[_admin])
async def staff(db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBAccount).where(DBAccount.platform_role.is_not(None))
                             .order_by(DBAccount.created_at))).scalars().all()
    return [{"id": a.id, "email": a.email, "role": a.platform_role, "two_step": a.totp_enabled_at is not None}
            for a in rows]


@router.post("/api/platform/staff", dependencies=[_admin])
async def grant_role(request: Request, db=Depends(accounts.platform_db)):
    body = await accounts._body(request)
    role = body.get("role")
    if role not in ROLES:
        raise accounts._fail(422, "invalid_field", field="role")
    account = await _by_email(db, accounts._email(body))
    if account.email_verified_at is None:
        raise accounts._fail(409, "email_not_verified")
    if role != "admin" and await _admins(db) == {account.id}:
        raise accounts._fail(409, "last_admin")
    account.platform_role = role
    await accounts._end_sessions(db, account.id)
    _audit(db, request, "platform.role_granted", await _workspace_of(db, account.id),
         {"account_id": account.id, "role": role})
    await db.commit()
    return {"id": account.id, "role": role}


@router.post("/api/platform/staff/revoke", dependencies=[_admin])
async def revoke_role(request: Request, db=Depends(accounts.platform_db)):
    account = await _by_email(db, accounts._email(await accounts._body(request)))
    if account.platform_role is None:
        raise accounts._fail(404, "not_found")
    if await _admins(db) == {account.id}:
        raise accounts._fail(409, "last_admin")
    account.platform_role = None
    await db.execute(update(DBOwnerKey).where(DBOwnerKey.account_id == account.id, DBOwnerKey.revoked_at.is_(None))
                     .values(revoked_at=utcnow_naive()))
    await db.execute(update(DBDevice).where(DBDevice.account_id == account.id).values(owner_trusted_at=None))
    await accounts._end_sessions(db, account.id)
    _audit(db, request, "platform.role_revoked", await _workspace_of(db, account.id), {"account_id": account.id})
    await db.commit()
    return {"id": account.id, "role": None}


# ---------------------------------------------------------------------------
# Accounts, workspaces and usage
# ---------------------------------------------------------------------------

def _account_out(account: DBAccount, full: bool) -> dict:
    return {"id": account.id, "email": account.email if full else mask_email(account.email),
            "username": account.username if full else mask_email(account.username),
            "role": account.platform_role, "verified": account.email_verified_at is not None,
            "suspended": account.suspended_at is not None, "two_step": account.totp_enabled_at is not None,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "last_login_at": account.last_login_at.isoformat() if account.last_login_at else None}


@router.get("/api/platform/accounts", dependencies=[_developer])
async def list_accounts(request: Request, q: str = "", limit: int = 50, offset: int = 0,
                        db=Depends(accounts.platform_db)):
    full = _sees_addresses(request)
    query = select(DBAccount).order_by(DBAccount.created_at.desc())
    if q:
        text = q.lower()[:200]
        # A developer must not be able to probe for an address by searching.
        matches = [func.lower(DBAccount.id) == text]
        if full:
            matches += [func.lower(DBAccount.email).contains(text, autoescape=True),
                        func.lower(DBAccount.username).contains(text, autoescape=True)]
        query = query.where(or_(*matches))
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar()
    rows = (await db.execute(query.limit(max(1, min(limit, 200))).offset(max(0, offset)))).scalars().all()
    return {"total": total, "accounts": [_account_out(row, full) for row in rows]}


@router.get("/api/platform/accounts/{account_id}", dependencies=[_developer])
async def account_detail(account_id: str, request: Request, db=Depends(accounts.platform_db)):
    account = await db.get(DBAccount, account_id)
    if account is None:
        raise accounts._fail(404, "not_found")
    spaces = []
    for _, tenant in await accounts.memberships(db, account.id):
        state = await plan_state.compute(db, tenant.id)
        stored = (await db.execute(select(DBTenantUsage.bytes).where(DBTenantUsage.tenant_id == tenant.id))).scalar()
        spaces.append({"id": tenant.id, "slug": tenant.slug, "plan": state.plan if state else None,
                       "source": state.source if state else None, "access": state.access if state else None,
                       "stored_bytes": stored or 0})
    devices = (await db.execute(select(DBDevice).where(DBDevice.account_id == account.id))).scalars().all()
    return {**_account_out(account, _sees_addresses(request)), "workspaces": spaces,
            "devices": [{"id": d.id, "trusted": d.owner_trusted_at is not None,
                         "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None} for d in devices]}


async def _customer_account(db, account_id: str) -> DBAccount:
    account = await db.get(DBAccount, account_id)
    if account is None:
        raise accounts._fail(404, "not_found")
    if account.platform_role is not None:
        raise accounts._fail(409, "staff_account")  # take the role away first
    return account


@router.post("/api/platform/accounts/{account_id}/suspend", dependencies=[_admin])
async def suspend_account(account_id: str, request: Request, db=Depends(accounts.platform_db)):
    suspended = (await accounts._body(request)).get("suspended", True) is not False
    account = await _customer_account(db, account_id)
    account.suspended_at = utcnow_naive() if suspended else None
    if suspended:
        await accounts._end_sessions(db, account.id)
    _audit(db, request, "platform.account_suspended" if suspended else "platform.account_restored",
         await _workspace_of(db, account.id), {"account_id": account.id})
    await db.commit()
    return {"id": account.id, "suspended": suspended}


@router.delete("/api/platform/accounts/{account_id}", dependencies=[_admin])
async def delete_account(account_id: str, request: Request, db=Depends(accounts.platform_db)):
    account = await _customer_account(db, account_id)
    _audit(db, request, "platform.account_deleted", await _workspace_of(db, account.id), {"account_id": account.id})
    await accounts._end_sessions(db, account.id)
    account.deletion_requested_at = utcnow_naive() - accounts.DELETION_DELAY
    await db.flush()
    await accounts.purge_due_accounts(db)
    return {"deleted": account_id}


@router.get("/api/platform/workspaces", dependencies=[_developer])
async def workspaces(limit: int = 50, offset: int = 0, db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBTenant).order_by(DBTenant.created_at.desc())
                             .limit(max(1, min(limit, 200))).offset(max(0, offset)))).scalars().all()
    ids = [row.id for row in rows]
    stored = dict((await db.execute(select(DBTenantUsage.tenant_id, DBTenantUsage.bytes)
                                    .where(DBTenantUsage.tenant_id.in_(ids)))).all())
    users = dict((await db.execute(select(DBUser.tenant_id, func.count()).where(
        DBUser.tenant_id.in_(ids), DBUser.deleted_at.is_(None)).group_by(DBUser.tenant_id))).all())
    out = []
    for tenant in rows:
        state = await plan_state.compute(db, tenant.id)
        out.append({"id": tenant.id, "slug": tenant.slug, "status": tenant.status,
                    "plan": state.plan if state else None, "source": state.source if state else None,
                    "access": state.access if state else None, "users": users.get(tenant.id, 0),
                    "stored_bytes": stored.get(tenant.id, 0)})
    return out


async def _tenant(db, tenant_id: str) -> DBTenant:
    tenant = await db.get(DBTenant, tenant_id)
    if tenant is None:
        raise accounts._fail(404, "not_found")
    return tenant


@router.get("/api/platform/workspaces/{tenant_id}/content", dependencies=[_admin])
async def workspace_content(tenant_id: str, request: Request, db=Depends(accounts.platform_db)):
    """Read-only, and only while the customer's permission is active."""
    await _tenant(db, tenant_id)
    now = utcnow_naive()
    grant = (await db.execute(select(DBSupportGrant).where(
        DBSupportGrant.tenant_id == tenant_id, DBSupportGrant.revoked_at.is_(None),
        DBSupportGrant.expires_at > now).limit(1))).scalar_one_or_none()
    if grant is None:
        raise accounts._fail(403, "no_support_grant")
    projects = (await db.execute(select(DBProject).where(DBProject.tenant_id == tenant_id))).scalars().all()
    commits = (await db.execute(select(DBCommit).where(DBCommit.tenant_id == tenant_id)
                                .order_by(DBCommit.timestamp.desc()).limit(50))).scalars().all()
    _audit(db, request, "support.content_read", tenant_id, {"grant_id": grant.id})
    await db.commit()
    return {"expires_at": grant.expires_at.isoformat(),
            "projects": [{"id": p.id, "name": p.name} for p in projects],
            "commits": [{"hash": c.hash, "project_id": c.project_id, "message": c.message, "author": c.author,
                         "timestamp": c.timestamp.isoformat() if c.timestamp else None} for c in commits]}


# ---------------------------------------------------------------------------
# Plans, trials, licenses, discounts
# ---------------------------------------------------------------------------

def _whole(value, field: str, minimum: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise accounts._fail(422, "invalid_field", field=field)
    return value


@router.put("/api/platform/workspaces/{tenant_id}/plan", dependencies=[_admin])
async def grant_plan(tenant_id: str, request: Request, db=Depends(accounts.platform_db)):
    """A free plan for a while, without a payment or a key."""
    body = await accounts._body(request)
    await _tenant(db, tenant_id)
    plan = body.get("plan")
    if plan not in pricing.load_catalog()["plans"]:
        raise accounts._fail(422, "invalid_field", field="plan")
    days = _whole(body.get("days"), "days", 1, 366)
    users = _whole(body.get("users", 5), "users", 1, 100_000)
    now = utcnow_naive()
    row = DBLicense(tenant_id=tenant_id, license_id=f"grant-{secrets.token_hex(8)}", firm="granted", plan=plan,
                    users=users, key_text="manual", starts_at=now, ends_at=now + timedelta(days=days))
    db.add(row)
    await db.flush()
    await plan_state.apply(db, tenant_id)
    _audit(db, request, "platform.plan_granted", tenant_id, {"plan": plan, "days": days, "license_id": row.license_id})
    await db.commit()
    return {"license_id": row.license_id, "ends_at": row.ends_at.isoformat()}


@router.get("/api/platform/licenses", dependencies=[_admin])
async def licenses(db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBLicense).order_by(DBLicense.ends_at.desc()).limit(500))).scalars().all()
    return [{"license_id": r.license_id, "workspace": r.tenant_id, "firm": r.firm, "plan": r.plan, "users": r.users,
             "ends_at": r.ends_at.isoformat(), "revoked": r.revoked_at is not None} for r in rows]


@router.get("/api/platform/trials", dependencies=[_admin])
async def trials(db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBTrial).order_by(DBTrial.started_at.desc()).limit(500))).scalars().all()
    return [{"id": r.id, "account_id": r.account_id, "workspace": r.workspace_id, "ends_at": r.ends_at.isoformat(),
             "reset": r.reset_at is not None} for r in rows]


@router.post("/api/platform/trials/{trial_id}/reset", dependencies=[_admin])
async def reset_trial(trial_id: str, request: Request, db=Depends(accounts.platform_db)):
    """Clears a false device match; the trial no longer counts."""
    row = await db.get(DBTrial, trial_id)
    if row is None:
        raise accounts._fail(404, "not_found")
    row.reset_at = utcnow_naive()
    await db.flush()
    await plan_state.apply(db, row.workspace_id)
    _audit(db, request, "platform.trial_reset", row.workspace_id, {"trial_id": row.id})
    await db.commit()
    return {"id": row.id}


async def _apply_discount(db, tenant_id: str, now, removed: bool = False) -> None:
    """The provider learns at once; a refusal is left to the hourly run."""
    try:
        await programs.sync_discount(db, tenant_id, now, removed=removed)
    except billing_base.BillingError:
        pass


@router.get("/api/platform/discounts", dependencies=[_admin])
async def discounts(db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBDiscount).order_by(DBDiscount.starts_at.desc()).limit(500))).scalars().all()
    return [{"id": r.id, "workspace": r.tenant_id, "program": r.program, "percent": r.percent,
             "ends_at": r.ends_at.isoformat() if r.ends_at else None} for r in rows]


@router.post("/api/platform/discounts", dependencies=[_admin])
async def add_discount(request: Request, db=Depends(accounts.platform_db)):
    body = await accounts._body(request)
    tenant = await _tenant(db, accounts._text(body, "workspace", limit=64))
    program = accounts._text(body, "program", limit=40)
    catalog_entry = pricing.load_catalog()["discounts"].get(program, {})
    percent = _whole(body.get("percent", catalog_entry.get("percent")), "percent", 1, 100)
    months = body.get("months", catalog_entry.get("months", 12))
    months = None if months is None else _whole(months, "months", 1, 120)
    if not await programs.fits(db, tenant.id, program):
        raise accounts._fail(409, "too_many_users", max_users=catalog_entry["max_users"])
    now = utcnow_naive()
    row = DBDiscount(tenant_id=tenant.id, program=program, percent=percent, starts_at=now, approved_by=_actor(request),
                     ends_at=None if months is None else now + timedelta(days=30 * months))
    db.add(row)
    await db.flush()
    _audit(db, request, "platform.discount_added", tenant.id, {"program": program, "percent": percent})
    await _apply_discount(db, tenant.id, now)
    await db.commit()
    return {"id": row.id, "percent": percent}


@router.delete("/api/platform/discounts/{discount_id}", dependencies=[_admin])
async def remove_discount(discount_id: str, request: Request, db=Depends(accounts.platform_db)):
    row = await db.get(DBDiscount, discount_id)
    if row is None:
        raise accounts._fail(404, "not_found")
    _audit(db, request, "platform.discount_removed", row.tenant_id, {"program": row.program})
    await db.execute(delete(DBDiscount).where(DBDiscount.id == discount_id))
    await _apply_discount(db, row.tenant_id, utcnow_naive(), removed=True)
    await db.commit()
    return {"removed": discount_id}


# ---------------------------------------------------------------------------
# Money, audit, health
# ---------------------------------------------------------------------------

@router.get("/api/platform/revenue", dependencies=[_admin])
async def revenue(db=Depends(accounts.platform_db)):
    rows = (await db.execute(select(DBSubscription).where(
        DBSubscription.status.in_(("active", "past_due"))))).scalars().all()
    monthly: dict[str, int] = {}
    plans: dict[str, int] = {}
    for row in rows:
        currency = row.price["currency"]
        monthly[currency] = monthly.get(currency, 0) + billing_service.monthly_cents(row.price, row.users,
                                                                                     row.discount_percent)
        plans[row.plan] = plans.get(row.plan, 0) + 1
    return {"subscriptions": len(rows), "monthly_cents": monthly, "by_plan": plans,
            "past_due": sum(1 for row in rows if row.status == "past_due")}


@router.get("/api/platform/audit", dependencies=[_developer])
async def audit(limit: int = 100, action: str = "", db=Depends(accounts.platform_db)):
    query = select(DBAuditLog).order_by(DBAuditLog.ts.desc(), DBAuditLog.id.desc()).limit(max(1, min(limit, 500)))
    if action:
        query = query.where(DBAuditLog.action == action)
    rows = (await db.execute(query)).scalars().all()
    return [{"ts": r.ts.isoformat() if r.ts else None, "username": r.username, "action": r.action,
             "workspace": r.tenant_id, "status": r.status_code} for r in rows]


@router.get("/api/platform/health", dependencies=[_developer])
async def health(db=Depends(accounts.platform_db)):
    async def count(model, *where) -> int:
        return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar() or 0

    failed = (await db.execute(select(DBJobRun.name, DBJobRun.error).where(
        DBJobRun.error.is_not(None), DBJobRun.started_at > utcnow_naive() - timedelta(days=1)))).all()
    return {"accounts": await count(DBAccount), "workspaces": await count(DBTenant),
            "open_tickets": await count(DBSupportTicket, DBSupportTicket.status != "closed"),
            "mail_waiting": await count(DBEmailOutbox, DBEmailOutbox.sent_at.is_(None)),
            "failed_jobs": [{"name": name, "error": error} for name, error in failed],
            "stored_bytes": (await db.execute(select(func.coalesce(func.sum(DBTenantUsage.bytes), 0)))).scalar(),
            "edition": "cloud" if edition.is_cloud() else "selfhosted"}

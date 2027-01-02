"""Settings, limits, mailed tokens, workspaces and sessions: what every account route uses."""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, quote
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select, update
from av_server.audit import audit
from av_core import passwords
from av_server import edition, entitlements, identity, mailer, rate_limit
from av_server.database import system_session_factory
from av_server.models import DEFAULT_TENANT_ID, DBAccount, DBEmailToken, DBRoleBinding, DBSession, DBTenant, DBUser, utcnow_naive
from av_server.redis_cache import cache

router = APIRouter()

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
TOKEN_TTL = {"verify_email": timedelta(hours=24), "password_reset": timedelta(hours=1),
             "email_change": timedelta(hours=24), "oauth_login": timedelta(minutes=5),
             "owner_reset": timedelta(minutes=15), "owner_device": timedelta(minutes=10),
             "price_accept": timedelta(days=90)}
INVITE_TTL = timedelta(days=7)
DELETION_DELAY = timedelta(days=14)
REFRESH_COOKIE, STATE_COOKIE = "av_refresh", "av_oauth_state"
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")
_ROLE_IDS = {name: f"role-{name}" for name in ("owner", "admin", "maintainer", "trainer", "reviewer", "reader")}

#: Per-address limits count in the middleware; this one counts per email or login name.
_login_limiter = rate_limit.WindowRateLimiter({"login": rate_limit.Limit(10, 60)})


def enabled() -> bool:
    return edition.is_cloud() or os.environ.get("AV_ACCOUNTS") == "1"


def _require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=404, detail="accounts_disabled: set AV_ACCOUNTS=1 on this server")


async def system_db():
    """A session that sees platform tables, for routes that also exist where accounts are switched off."""
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        yield db


async def platform_db():
    _require_enabled()
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        yield db


def public_url() -> str:
    # Never the request's Host header: a forged one would put an attacker's address into a reset mail.
    return os.environ.get("AV_PUBLIC_URL", "http://localhost:8000").rstrip("/")


def _fail(status: int, error: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": error, **extra})


def _audit(db, account_id: str | None, action: str, tenant_id: str | None = None, details: dict | None = None,
           status_code: int = 200) -> None:
    audit(db, f"account:{account_id}" if account_id else None, action, tenant_id or DEFAULT_TENANT_ID, details,
          status_code)


def _throttle(subject: str) -> None:
    retry = _login_limiter.check(subject.lower(), "login")
    if retry is not None:
        raise HTTPException(status_code=429, detail={"error": "too_many_attempts"}, headers={"Retry-After": str(retry)})


async def _body(request: Request) -> dict:
    if "application/x-www-form-urlencoded" in request.headers.get("content-type", ""):
        return {key: values[0] for key, values in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _text(body: dict, key: str, required: bool = True, limit: int = 300) -> str:
    value = body.get(key)
    if value in (None, "") and not required:
        return ""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise _fail(422, "invalid_field", field=key)
    return value


def _email(body: dict, key: str = "email", required: bool = True) -> str:
    value = _text(body, key, required).strip().lower()
    if value and not _EMAIL.match(value):
        raise _fail(422, "invalid_field", field=key)
    return value


def _locale(body: dict) -> str:
    return body.get("locale") if body.get("locale") in mailer.LOCALES else "en"


def _new_password(body: dict, key: str = "password") -> str:
    value = body.get(key)
    try:
        passwords.check_policy(value)
    except passwords.PasswordError as exc:
        raise _fail(422, "weak_password", message=str(exc))
    return value


# ---------------------------------------------------------------------------
# Mailed tokens
# ---------------------------------------------------------------------------

def _issue_token(db, purpose: str, email: str, account_id: str | None, payload: dict | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(DBEmailToken(token_hash=identity.hash_token(raw), account_id=account_id, email=email, purpose=purpose,
                        payload=payload, expires_at=utcnow_naive() + TOKEN_TTL[purpose]))
    return raw


async def _take_token(db, raw: str, purpose: str) -> DBEmailToken:
    """Single use: the row is claimed by one atomic update, so a second click or a racing request finds nothing."""
    now = utcnow_naive()
    row = (await db.execute(
        update(DBEmailToken)
        .where(DBEmailToken.token_hash == identity.hash_token(str(raw)), DBEmailToken.purpose == purpose,
               DBEmailToken.used_at.is_(None), DBEmailToken.expires_at > now)
        .values(used_at=now).returning(DBEmailToken)
    )).scalar_one_or_none()
    if row is None:
        raise _fail(400, "invalid_or_expired_token")
    return row


def _link(purpose: str, token: str) -> str:
    return f"{public_url()}/api/account/confirm?purpose={purpose}&token={quote(token)}"


# ---------------------------------------------------------------------------
# Workspaces
# ---------------------------------------------------------------------------

async def memberships(db, account_id: str) -> list[tuple[DBUser, DBTenant]]:
    rows = await db.execute(
        select(DBUser, DBTenant).join(DBTenant, DBTenant.id == DBUser.tenant_id)
        .where(DBUser.account_id == account_id, DBUser.deleted_at.is_(None), DBUser.status == "active",
               DBTenant.status == "active")
        .order_by(DBUser.created_at))
    return [(user, tenant) for user, tenant in rows.all()]


def _username_for(account: DBAccount) -> str:
    base = account.username or (account.email or "user").split("@")[0]
    return re.sub(r"[^A-Za-z0-9._-]", "-", base)[:40] or "user"


async def add_member(db, account: DBAccount, tenant_id: str, role: str) -> DBUser:
    """The account's user in a workspace, created with `role` if it is not a member yet. Holds the workspace row
    while counting, so two people cannot take the last seat together."""
    await db.execute(select(DBTenant.id).where(DBTenant.id == tenant_id).with_for_update())
    existing = (await db.execute(select(DBUser).where(
        DBUser.tenant_id == tenant_id, DBUser.account_id == account.id))).scalar_one_or_none()
    if existing is not None and existing.deleted_at is None:
        return existing
    await entitlements.require_seat(db, tenant_id)
    if existing is not None:
        existing.deleted_at, existing.status = None, "active"
        user = existing
    else:
        name = _username_for(account)
        taken = (await db.execute(select(func.count()).select_from(DBUser).where(
            DBUser.tenant_id == tenant_id, DBUser.username == name))).scalar()
        email_taken = account.email and (await db.execute(select(func.count()).select_from(DBUser).where(
            DBUser.tenant_id == tenant_id, DBUser.email == account.email))).scalar()
        user = DBUser(tenant_id=tenant_id, username=f"{name}-{secrets.token_hex(3)}" if taken else name,
                      email=None if email_taken else account.email, display_name=account.display_name,
                      source="local", account_id=account.id)
        db.add(user)
        await db.flush()
    await db.execute(delete(DBRoleBinding).where(
        DBRoleBinding.tenant_id == tenant_id, DBRoleBinding.subject_type == "user", DBRoleBinding.subject_id == user.id))
    db.add(DBRoleBinding(tenant_id=tenant_id, subject_type="user", subject_id=user.id, role_id=_ROLE_IDS[role],
                         scope_type="tenant", created_by="account"))
    return user


def _plan_settings(plan: str) -> dict:
    return {entitlements.KEY: entitlements.normalize({"plan": plan})}


async def ensure_workspace(db, account: DBAccount) -> tuple[DBUser, DBTenant]:
    """The workspace a sign-in opens. A cloud account without one gets its own, on the free plan."""
    found = await memberships(db, account.id)
    if found:
        return found[0]
    if not edition.is_cloud():
        raise _fail(403, "no_workspace", message="ask the owner of this server for a join code")
    slug = f"{_username_for(account).lower()}-{secrets.token_hex(4)}"
    tenant = DBTenant(slug=slug, name=account.display_name or _username_for(account), status="active",
                      settings=_plan_settings("private"))
    db.add(tenant)
    await db.flush()
    return await add_member(db, account, tenant.id, "owner"), tenant


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

async def _end_sessions(db, account_id: str, family: str | None = None, keep_family: str | None = None) -> None:
    query = select(DBSession).where(DBSession.account_id == account_id, DBSession.revoked_at.is_(None))
    if family:
        query = query.where(DBSession.family == family)
    if keep_family:
        query = query.where(DBSession.family != keep_family)
    rows = (await db.execute(query)).scalars().all()
    for row in rows:
        row.revoked_at, row.refresh_hash = utcnow_naive(), None
    keys = [f"session:{row.token_hash}" for row in rows]
    if keys:
        identity.evict_cached(keys)
        try:
            await cache._client.publish(identity.REVOKE_CHANNEL, json.dumps({"keys": keys}))
        except Exception:  # other replicas fall back to the cache TTL
            pass


def _add_session(db, user: DBUser, account_id: str, request: Request, family: str | None = None) -> dict:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = utcnow_naive()
    family = family or secrets.token_hex(16)
    db.add(DBSession(user_id=user.id, tenant_id=user.tenant_id, account_id=account_id, family=family,
                     token_hash=identity.hash_token(access), refresh_hash=identity.hash_token(refresh),
                     issued_at=now, expires_at=now + ACCESS_TTL,
                     ip=request.client.host if request.client else None,
                     user_agent=(request.headers.get("user-agent") or "")[:200]))
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer",
            "expires_in": int(ACCESS_TTL.total_seconds()), "workspace": user.tenant_id, "family": family}


async def sign_in(db, account: DBAccount, request: Request, tenant_id: str | None = None) -> dict:
    if account.suspended_at is not None:
        raise _fail(403, "account_suspended")
    user, _ = await ensure_workspace(db, account)
    if tenant_id and tenant_id != user.tenant_id:
        match = [u for u, _ in await memberships(db, account.id) if u.tenant_id == tenant_id]
        if not match:
            raise _fail(404, "not_a_member")
        user = match[0]
    account.last_login_at = user.last_login_at = utcnow_naive()
    account.deletion_requested_at = None  # signing in keeps the account
    return _add_session(db, user, account.id, request)


def _token_response(request: Request, tokens: dict, use_cookie: bool) -> Response:
    """Browsers get the refresh token as a cookie that scripts cannot read and that only the refresh route receives."""
    body = dict(tokens)
    refresh = body.pop("refresh_token") if use_cookie else None
    response = JSONResponse(body)
    if refresh:
        response.set_cookie(REFRESH_COOKIE, refresh, max_age=int(REFRESH_TTL.total_seconds()), path="/api/account/refresh",
                            httponly=True, secure=True, samesite="strict")
    return response


async def current(request: Request, db=Depends(platform_db)) -> tuple[DBAccount, DBSession]:
    """The signed-in account behind the bearer token, or 401."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    session = None
    if scheme.lower() == "bearer" and token:
        session = (await db.execute(select(DBSession).where(
            DBSession.token_hash == identity.hash_token(token), DBSession.revoked_at.is_(None),
            DBSession.expires_at > utcnow_naive(), DBSession.account_id.is_not(None)))).scalar_one_or_none()
    account = await db.get(DBAccount, session.account_id) if session else None
    if account is None or account.suspended_at is not None:
        raise _fail(401, "sign_in_required")
    return account, session


def require_verified(account: DBAccount) -> None:
    """Trial, checkout, license redemption and cloud sync need a proven address; nothing else does."""
    if account.email_verified_at is None:
        raise _fail(403, "email_not_verified")

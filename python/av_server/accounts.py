"""Accounts: sign-up, sign-in, sessions, two-step codes, workspaces and invitations (`/api/account/*`).

The cloud edition always serves these routes. A self-hosted server serves them only with `AV_ACCOUNTS=1`, so an
upgraded server never lets a stranger sign up as its first owner."""
from __future__ import annotations

import html
import json
import os
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import delete, func, or_, select, update

from . import authz, device_flow, edition, entitlements, holds, identity, mailer, oauth_login, passwords, rate_limit, sso_crypto
from .database import system_session_factory
from .models import (
    DEFAULT_TENANT_ID,
    DBAccount,
    DBAccountIdentity,
    DBAuditLog,
    DBDevice,
    DBEmailToken,
    DBRole,
    DBRoleBinding,
    DBSession,
    DBSpentRefreshToken,
    DBSsoProvider,
    DBTenant,
    DBUser,
    DBWorkspaceInvite,
    utcnow_naive,
)
from .redis_cache import cache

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
    """One audit row in the caller's transaction. It names the account by id, never by address."""
    db.add(DBAuditLog(username=f"account:{account_id}" if account_id else None, action=action, details=details,
                      status_code=status_code, tenant_id=tenant_id or DEFAULT_TENANT_ID, ts=utcnow_naive()))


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


# ---------------------------------------------------------------------------
# Sign-up and verification
# ---------------------------------------------------------------------------

@router.get("/api/account/options")
async def options():
    """What a sign-in screen can offer; answers even when accounts are off."""
    return {"enabled": enabled(), "edition": "cloud" if edition.is_cloud() else "selfhosted",
            "email_configured": mailer.configured(), "oauth": oauth_login.enabled_providers()}


async def _invite_for(db, code: str) -> DBWorkspaceInvite:
    row = (await db.execute(select(DBWorkspaceInvite).where(
        DBWorkspaceInvite.code_hash == identity.hash_token(code)).with_for_update())).scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at <= utcnow_naive() or row.uses >= row.max_uses:
        raise _fail(400, "invalid_or_expired_invite")
    return row


async def _first_owner_allowed(db) -> bool:
    return not (await db.execute(select(func.count()).select_from(DBUser).where(
        DBUser.tenant_id == DEFAULT_TENANT_ID))).scalar()


@router.post("/api/account/signup")
async def signup(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    password = _new_password(body)
    email = _email(body, required=edition.is_cloud())
    username = _text(body, "username", required=False).strip()
    code = _text(body, "code", required=False).strip()
    if not email and not _USERNAME.match(username):
        raise _fail(422, "invalid_field", field="username")
    if username and not _USERNAME.match(username):
        raise _fail(422, "invalid_field", field="username")
    _throttle(email or username)
    if edition.is_cloud() and not mailer.configured():
        raise _fail(503, "email_not_configured")
    invite = await _invite_for(db, code) if code else None
    if invite is not None and invite.email and invite.email != email:
        raise _fail(400, "invalid_or_expired_invite")
    first_owner = False
    if not edition.is_cloud() and invite is None:
        await db.execute(select(DBTenant.id).where(DBTenant.id == DEFAULT_TENANT_ID).with_for_update())
        if not await _first_owner_allowed(db):
            raise _fail(403, "invite_required")
        first_owner = True
    # Hash before looking anything up, so a taken and a free address take the same time.
    password_hash = await passwords.hash_async(password)
    same = [DBAccount.email == email] if email else []
    same += [DBAccount.username == username] if username else []
    existing = (await db.execute(select(DBAccount).where(or_(*same)))).scalars().first()
    proven = invite is not None and invite.email == email and bool(email)
    if existing is not None:
        if email and existing.email == email and mailer.configured():
            raw = _issue_token(db, "password_reset", email, existing.id)
            mailer.queue(db, email, "already_registered", existing.locale, link=_link("reset", raw))
            await db.commit()
        elif not edition.is_cloud():
            raise _fail(409, "name_taken")
        return {"status": "check_email"}
    account = DBAccount(email=email or None, username=username or None, password_hash=password_hash,
                        display_name=_text(body, "display_name", required=False, limit=80) or None,
                        locale=_locale(body), email_verified_at=utcnow_naive() if proven else None)
    db.add(account)
    await db.flush()
    if first_owner:
        tenant = await db.get(DBTenant, DEFAULT_TENANT_ID)
        if entitlements.of(tenant.settings) is None:
            tenant.settings = {**(tenant.settings or {}), **_plan_settings("cooperation")}
            await db.flush()
        await add_member(db, account, DEFAULT_TENANT_ID, "owner")
    elif invite is not None:
        await add_member(db, account, invite.tenant_id, invite.role)
        invite.uses += 1
    if email and not proven and mailer.configured():
        raw = _issue_token(db, "verify_email", email, account.id)
        mailer.queue(db, email, "verify_email", account.locale, link=_link("verify", raw))
    _audit(db, account.id, "account.signup", DEFAULT_TENANT_ID if first_owner else invite and invite.tenant_id)
    await db.commit()
    return {"status": "check_email" if edition.is_cloud() else "created"}


async def _verify(db, token: str) -> dict:
    row = await _take_token(db, token, "verify_email")
    account = await db.get(DBAccount, row.account_id)
    if account is None or account.email != row.email:
        raise _fail(400, "invalid_or_expired_token")
    account.email_verified_at = utcnow_naive()
    await db.commit()
    return {"status": "verified"}


async def _change_email(db, token: str) -> dict:
    row = await _take_token(db, token, "email_change")
    account = await db.get(DBAccount, row.account_id)
    clash = (await db.execute(select(DBAccount.id).where(DBAccount.email == row.email))).scalar_one_or_none()
    if account is None or (clash and clash != account.id):
        raise _fail(400, "invalid_or_expired_token")
    account.email, account.email_verified_at = row.email, utcnow_naive()
    for user, _ in await memberships(db, account.id):
        user.email = row.email
    await _end_sessions(db, account.id, keep_family=(row.payload or {}).get("family"))
    await db.commit()
    return {"status": "email_changed"}


async def _reset(db, token: str, password: str) -> dict:
    row = await _take_token(db, token, "password_reset")
    account = await db.get(DBAccount, row.account_id)
    if account is None or account.email != row.email:
        raise _fail(400, "invalid_or_expired_token")
    account.password_hash = await passwords.hash_async(password)
    account.email_verified_at = account.email_verified_at or utcnow_naive()  # the mail reached its owner
    await _end_sessions(db, account.id)
    await db.commit()
    return {"status": "password_set"}


@router.post("/api/account/verify-email")
async def verify_email(request: Request, db=Depends(platform_db)):
    token = _text(await _body(request), "token")
    _audit(db, None, "account.verify_email")
    return await _verify(db, token)


@router.post("/api/account/password/forgot")
async def password_forgot(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    email = _email(body)
    _throttle(email)
    if not mailer.configured():
        raise _fail(503, "email_not_configured")
    account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
    if account is not None:
        raw = _issue_token(db, "password_reset", email, account.id)
        mailer.queue(db, email, "password_reset", account.locale, link=_link("reset", raw))
        _audit(db, account.id, "account.password_forgot")
        await db.commit()
    return {"status": "check_email"}


@router.post("/api/account/password/reset")
async def password_reset(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    token, password = _text(body, "token"), _new_password(body)
    _audit(db, None, "account.password_reset")
    return await _reset(db, token, password)


# ---------------------------------------------------------------------------
# The page behind a mailed link. The action happens on POST, because mail scanners open links.
# ---------------------------------------------------------------------------

_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Aether-Vault</title><style>body{{font:16px system-ui;max-width:26rem;margin:4rem auto;padding:0 1rem}}
input,button{{font:inherit;padding:.5rem;width:100%;box-sizing:border-box;margin:.4rem 0}}</style>
<h1>{title}</h1>{body}</html>"""
_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
_FORMS = {"price_accept": ("Accept the new price",
                           "<p>Confirm to accept the new price from your next payment.</p>"),
          "owner_reset": ("Approve the reset of the admin key",
                          "<p>Only confirm if you started this reset yourself.</p>"),
          "verify": ("Confirm your address", ""), "change": ("Confirm your new address", ""),
          "reset": ("Choose a new password",
                    '<label>New password<input type="password" name="password" minlength="10" required></label>'),
          "invite": ("Join the workspace",
                     '<label>Your email<input type="email" name="email" required></label>'
                     '<label>Password<input type="password" name="password" minlength="10" required></label>')}


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=html.escape(title), body=body), status_code=status, headers=_HEADERS)


@router.get("/api/account/confirm")
async def confirm_page(purpose: str = "", token: str = ""):
    if purpose != "owner_reset":
        _require_enabled()
    if purpose not in _FORMS or not token:
        return _page("This link is not valid", "", 400)
    title, fields = _FORMS[purpose]
    hidden = (f'<input type="hidden" name="purpose" value="{html.escape(purpose)}">'
              f'<input type="hidden" name="token" value="{html.escape(token)}">')
    return _page(title, f'<form method="post" action="/api/account/confirm">{hidden}{fields}'
                        '<button type="submit">Confirm</button></form>')


@router.post("/api/account/confirm")
async def confirm(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    purpose, token = body.get("purpose"), _text(body, "token")
    if purpose in _FORMS:
        _audit(db, None, f"account.confirm_{purpose}")  # rolled back with the request when the link is refused
    try:
        if purpose == "price_accept":
            from . import price_book

            await price_book.accept(db, token)
        elif purpose == "owner_reset":
            from . import platform_admin

            await platform_admin.approve_reset(db, token)
        elif purpose == "verify":
            await _verify(db, token)
        elif purpose == "change":
            await _change_email(db, token)
        elif purpose == "reset":
            await _reset(db, token, _new_password(body))
        elif purpose == "invite":
            invite = await _invite_for(db, token)
            if _email(body) != invite.email:
                raise _fail(400, "invalid_or_expired_invite")
            await _join_by_form(db, invite, body)
        else:
            return _page("This link is not valid", "", 400)
    except HTTPException as exc:
        error = exc.detail.get("error", "") if isinstance(exc.detail, dict) else str(exc.detail)
        return _page("That did not work", f"<p>{html.escape(error.replace('_', ' '))}</p>", exc.status_code)
    return _page("Done", "<p>You can close this page and sign in.</p>")


async def _join_by_form(db, invite: DBWorkspaceInvite, body: dict) -> None:
    """An invitation mail proves the address, so it may create the account or add an existing one."""
    account = (await db.execute(select(DBAccount).where(DBAccount.email == invite.email))).scalar_one_or_none()
    if account is None:
        account = DBAccount(email=invite.email, password_hash=await passwords.hash_async(_new_password(body)),
                            email_verified_at=utcnow_naive(), locale="en")
        db.add(account)
        await db.flush()
    elif not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise _fail(401, "invalid_credentials")
    await add_member(db, account, invite.tenant_id, invite.role)
    invite.uses += 1
    await db.commit()


# ---------------------------------------------------------------------------
# Sign-in, refresh, sign-out
# ---------------------------------------------------------------------------

async def _check_totp(account: DBAccount, code) -> None:
    if account.totp_enabled_at is None:
        return
    if not code:
        raise _fail(401, "totp_required")
    if not passwords.verify_totp(sso_crypto.decrypt_value(account.totp_secret), str(code)):
        raise _fail(401, "invalid_totp")


@router.post("/api/account/login")
async def login(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    name = _text(body, "login").strip()
    password = _text(body, "password", limit=passwords.MAX_LENGTH)
    _throttle(name)
    account = (await db.execute(select(DBAccount).where(
        or_(DBAccount.email == name.lower(), DBAccount.username == name)))).scalars().first()
    if not await passwords.verify_async(password, account.password_hash if account else None):
        _audit(db, account.id if account else None, "account.login_failed", status_code=401)
        await db.commit()
        raise _fail(401, "invalid_credentials")
    await _check_totp(account, body.get("totp"))
    tokens = await sign_in(db, account, request, body.get("workspace"))
    _audit(db, account.id, "account.login", tokens["workspace"])
    await db.commit()
    return _token_response(request, tokens, bool(body.get("cookie")))


@router.post("/api/account/refresh")
async def refresh(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    from_cookie = not body.get("refresh_token")
    raw = body.get("refresh_token") or request.cookies.get(REFRESH_COOKIE)
    if not raw or not isinstance(raw, str):
        raise _fail(401, "sign_in_required")
    hashed = identity.hash_token(raw)
    session = (await db.execute(select(DBSession).where(DBSession.refresh_hash == hashed).with_for_update())
               ).scalar_one_or_none()
    if session is None:
        spent = await db.get(DBSpentRefreshToken, hashed)
        if spent is not None:  # someone kept a copy: end that sign-in for both
            account_id = (await db.execute(select(DBSession.account_id).where(DBSession.family == spent.family)
                                           .limit(1))).scalar_one_or_none()
            if account_id:
                await _end_sessions(db, account_id, family=spent.family)
                _audit(db, account_id, "account.refresh_reused", status_code=401)
                await db.commit()
        raise _fail(401, "sign_in_required")
    account = await db.get(DBAccount, session.account_id)
    user = await db.get(DBUser, session.user_id)
    if (session.revoked_at is not None or session.issued_at + REFRESH_TTL <= utcnow_naive()
            or account is None or account.suspended_at is not None
            or user is None or user.deleted_at is not None or user.status != "active"):
        raise _fail(401, "sign_in_required")
    db.add(DBSpentRefreshToken(token_hash=hashed, family=session.family))
    session.revoked_at, session.refresh_hash = utcnow_naive(), None
    identity.evict_cached([f"session:{session.token_hash}"])
    tokens = _add_session(db, user, account.id, request, session.family)
    await db.commit()
    return _token_response(request, tokens, from_cookie)


@router.post("/api/account/logout")
async def logout(who=Depends(current), db=Depends(platform_db)):
    account, session = who
    await _end_sessions(db, account.id, family=session.family)
    _audit(db, account.id, "account.logout", session.tenant_id)
    await db.commit()
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie(REFRESH_COOKIE, path="/api/account/refresh")
    return response


@router.get("/api/account/me")
async def me(who=Depends(current), db=Depends(platform_db)):
    account, session = who
    spaces = await memberships(db, account.id)
    return {"id": account.id, "email": account.email, "username": account.username,
            "display_name": account.display_name, "email_verified": account.email_verified_at is not None,
            "two_step": account.totp_enabled_at is not None, "platform_role": account.platform_role,
            "workspace": session.tenant_id,
            "workspaces": [{"id": t.id, "name": t.name, "slug": t.slug,
                            "plan": (entitlements.of(t.settings) or {}).get("plan")} for _, t in spaces]}


@router.get("/api/account/sessions")
async def sessions(who=Depends(current), db=Depends(platform_db)):
    account, session = who
    rows = (await db.execute(select(DBSession).where(
        DBSession.account_id == account.id, DBSession.revoked_at.is_(None), DBSession.refresh_hash.is_not(None),
        DBSession.issued_at > utcnow_naive() - REFRESH_TTL).order_by(DBSession.issued_at.desc()))).scalars().all()
    return [{"id": r.family, "last_used": r.issued_at.isoformat(), "ip": r.ip, "device": r.user_agent,
             "current": r.family == session.family} for r in rows]


@router.delete("/api/account/sessions/{family}")
async def end_session(family: str, who=Depends(current), db=Depends(platform_db)):
    await _end_sessions(db, who[0].id, family=family)
    _audit(db, who[0].id, "account.session_ended", who[1].tenant_id)
    await db.commit()
    return {"status": "ended"}


@router.get("/api/account/workspaces")
async def workspaces(who=Depends(current), db=Depends(platform_db)):
    return [{"id": t.id, "name": t.name, "slug": t.slug, "current": t.id == who[1].tenant_id}
            for _, t in await memberships(db, who[0].id)]


@router.post("/api/account/workspaces/switch")
async def switch_workspace(request: Request, who=Depends(current), db=Depends(platform_db)):
    account, session = who
    tenant_id = _text(await _body(request), "workspace")
    match = [u for u, _ in await memberships(db, account.id) if u.tenant_id == tenant_id]
    if not match:
        raise _fail(404, "not_a_member")
    family = session.family
    await _end_sessions(db, account.id, family=family)
    tokens = _add_session(db, match[0], account.id, request)
    _audit(db, account.id, "account.switch_workspace", tenant_id)
    await db.commit()
    return _token_response(request, tokens, False)


@router.post("/api/account/email/change")
async def email_change(request: Request, who=Depends(current), db=Depends(platform_db)):
    account, session = who
    body = await _body(request)
    email = _email(body)
    _throttle(account.id)
    if not mailer.configured():
        raise _fail(503, "email_not_configured")
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise _fail(401, "invalid_credentials")
    taken = (await db.execute(select(DBAccount.id).where(DBAccount.email == email))).scalar_one_or_none()
    if not taken:
        raw = _issue_token(db, "email_change", email, account.id, {"family": session.family})
        mailer.queue(db, email, "email_change", account.locale, link=_link("change", raw))
    if account.email:
        reset = _issue_token(db, "password_reset", account.email, account.id)
        mailer.queue(db, account.email, "email_change_notice", account.locale, new_email=email, link=_link("reset", reset))
    _audit(db, account.id, "account.email_change_requested", session.tenant_id)
    await db.commit()
    return {"status": "check_email"}


# ---------------------------------------------------------------------------
# Two-step codes
# ---------------------------------------------------------------------------

@router.post("/api/account/totp/setup")
async def totp_setup(who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    if account.totp_enabled_at is not None:
        raise _fail(409, "two_step_already_on")
    secret = passwords.new_totp_secret()
    stored = sso_crypto.encrypt_value(secret)
    if stored == secret:
        raise _fail(503, "secret_key_missing", message="set AV_SECRET_KEY on the server first")
    account.totp_secret = stored
    _audit(db, account.id, "account.two_step_setup", who[1].tenant_id)
    await db.commit()
    label = quote(account.email or account.username or account.id)
    return {"secret": secret, "url": f"otpauth://totp/Aether-Vault:{label}?secret={secret}&issuer=Aether-Vault"}


@router.post("/api/account/totp/enable")
async def totp_enable(request: Request, who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    code = _text(await _body(request), "code")
    _throttle(account.id)
    if not account.totp_secret or not passwords.verify_totp(sso_crypto.decrypt_value(account.totp_secret), code):
        raise _fail(400, "invalid_totp")
    account.totp_enabled_at = utcnow_naive()
    _audit(db, account.id, "account.two_step_on", who[1].tenant_id)
    await db.commit()
    identity.evict_cached(None)  # staff routes read this flag from the cached session
    return {"status": "two_step_on"}


@router.post("/api/account/totp/disable")
async def totp_disable(request: Request, who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    body = await _body(request)
    _throttle(account.id)
    if edition.is_cloud() and account.platform_role:
        raise _fail(403, "two_step_required_for_staff")
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise _fail(401, "invalid_credentials")
    await _check_totp(account, body.get("code"))
    account.totp_secret = account.totp_enabled_at = None
    _audit(db, account.id, "account.two_step_off", who[1].tenant_id)
    await db.commit()
    return {"status": "two_step_off"}


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

def _may_manage_users(request: Request, account_session: DBSession) -> list[str]:
    principal = getattr(request.state, "principal", None)
    scopes = getattr(request.state, "scopes", None) or []
    if principal is None or principal.tenant_id != account_session.tenant_id:
        raise _fail(403, "scope_denied", required_scope="user:write")
    if "*" not in scopes and "user:write" not in scopes:
        raise _fail(403, "scope_denied", required_scope="user:write")
    return scopes


@router.post("/api/account/invites")
async def create_invite(request: Request, who=Depends(current), db=Depends(platform_db)):
    """An email invitation, or without `email` a join code for up to `max_uses` people."""
    account, session = who
    scopes = _may_manage_users(request, session)
    body = await _body(request)
    email = _email(body, required=False)
    role = body.get("role") or "maintainer"
    if role not in _ROLE_IDS:
        raise _fail(422, "invalid_field", field="role")
    permissions = (await db.execute(select(DBRole.permissions).where(DBRole.id == _ROLE_IDS[role]))).scalar_one()
    if not authz.can_grant(scopes, permissions):
        raise _fail(403, "grant_exceeds_creator")
    uses = 1 if email else body.get("max_uses", 2)
    if not isinstance(uses, int) or isinstance(uses, bool) or not 1 <= uses <= 100:
        raise _fail(422, "invalid_field", field="max_uses")
    if email and not mailer.configured():
        raise _fail(503, "email_not_configured")
    await entitlements.require_seat(db, session.tenant_id)
    code = secrets.token_urlsafe(9)
    row = DBWorkspaceInvite(tenant_id=session.tenant_id, email=email or None, code_hash=identity.hash_token(code),
                            role=role, max_uses=uses, expires_at=utcnow_naive() + INVITE_TTL,
                            created_by=account.id)
    db.add(row)
    if email:
        tenant = await db.get(DBTenant, session.tenant_id)
        mailer.queue(db, email, "invite", _locale(body), inviter=account.display_name or account.email or account.username,
                     workspace=tenant.name, link=_link("invite", code))
    _audit(db, account.id, "workspace.invite", session.tenant_id, {"invite_id": row.id, "role": role, "uses": uses})
    await db.commit()
    return {"id": row.id, "expires_at": row.expires_at.isoformat(), **({} if email else {"code": code})}


@router.get("/api/account/invites")
async def list_invites(request: Request, who=Depends(current), db=Depends(platform_db)):
    _may_manage_users(request, who[1])
    rows = (await db.execute(select(DBWorkspaceInvite).where(
        DBWorkspaceInvite.tenant_id == who[1].tenant_id, DBWorkspaceInvite.revoked_at.is_(None),
        DBWorkspaceInvite.expires_at > utcnow_naive(), DBWorkspaceInvite.uses < DBWorkspaceInvite.max_uses))
    ).scalars().all()
    return [{"id": r.id, "email": r.email, "role": r.role, "uses": r.uses, "max_uses": r.max_uses,
             "expires_at": r.expires_at.isoformat()} for r in rows]


@router.delete("/api/account/invites/{invite_id}")
async def revoke_invite(invite_id: str, request: Request, who=Depends(current), db=Depends(platform_db)):
    _may_manage_users(request, who[1])
    result = await db.execute(update(DBWorkspaceInvite).where(
        DBWorkspaceInvite.id == invite_id, DBWorkspaceInvite.tenant_id == who[1].tenant_id)
        .values(revoked_at=utcnow_naive()))
    if not result.rowcount:
        raise _fail(404, "not_found")
    _audit(db, who[0].id, "workspace.invite_revoked", who[1].tenant_id, {"invite_id": invite_id})
    await db.commit()
    return {"status": "revoked"}


@router.post("/api/account/join")
async def join(request: Request, who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    code = _text(await _body(request), "code").strip()
    _throttle(account.id)
    invite = await _invite_for(db, code)
    if invite.email and (invite.email != account.email or account.email_verified_at is None):
        raise _fail(400, "invalid_or_expired_invite")
    await add_member(db, account, invite.tenant_id, invite.role)
    invite.uses += 1
    _audit(db, account.id, "workspace.join", invite.tenant_id)
    await db.commit()
    return {"status": "joined", "workspace": invite.tenant_id}


# ---------------------------------------------------------------------------
# SSO for a workspace, and the browser sign-in the desktop app and CLI use
# ---------------------------------------------------------------------------

@router.get("/api/account/sso-options")
async def sso_options(workspace: str = "", db=Depends(platform_db)):
    """A workspace's sign-in providers by name; `GET /api/sso-providers` itself needs admin rights."""
    rows = (await db.execute(
        select(DBSsoProvider.id, DBSsoProvider.name, DBSsoProvider.kind)
        .join(DBTenant, DBTenant.id == DBSsoProvider.tenant_id)
        .where(DBTenant.slug == workspace, DBTenant.status == "active", DBSsoProvider.enabled.is_(True)))).all()
    return [{"id": i, "name": n, "kind": k} for i, n, k in rows]


DEVICE_TTL, DEVICE_INTERVAL = 600, 3


@router.post("/api/account/device/code")
async def device_code():
    _require_enabled()
    result = await device_flow.create("account", DEVICE_TTL)
    webui = os.environ.get("AV_WEBUI_URL", "http://localhost:3000").rstrip("/")
    return {"device_code": result["device_code"], "user_code": result["user_code"],
            "verification_uri": f"{webui}/device?user_code={result['user_code']}",
            "expires_in": DEVICE_TTL, "interval": DEVICE_INTERVAL}


@router.post("/api/account/device/approve")
async def device_approve(request: Request, who=Depends(current), db=Depends(platform_db)):
    """The signed-in browser confirms the code shown by the app; the app gets its own sign-in."""
    account, session = who
    user_code = _text(await _body(request), "user_code").strip().upper()
    _throttle(account.id)
    pending = await device_flow.lookup_by_user_code(user_code)
    if pending is None or pending.get("provider_id") != "account" or pending.get("status") != "pending":
        raise _fail(404, "unknown_or_expired_code")
    tokens = _add_session(db, await db.get(DBUser, session.user_id), account.id, request)
    _audit(db, account.id, "account.device_approved", session.tenant_id)
    await db.commit()
    await device_flow.approve(user_code, json.dumps(tokens))
    return {"status": "approved"}


@router.post("/api/account/device/token")
async def device_token(request: Request):
    _require_enabled()
    code = _text(await _body(request), "device_code")
    status, tokens = await device_flow.poll(code)
    if status != "approved":
        raise _fail(400, "authorization_pending" if status == "pending" else "expired_token")
    return json.loads(tokens)


# ---------------------------------------------------------------------------
# GitHub and Google
# ---------------------------------------------------------------------------

def _provider(name: str) -> oauth_login.Provider:
    provider = oauth_login.PROVIDERS.get(name)
    if provider is None or not provider.enabled:
        raise _fail(404, "sign_in_method_off")
    return provider


def _redirect_uri(name: str) -> str:
    return f"{public_url()}/api/account/oauth/{name}/callback"


@router.get("/api/account/oauth/{provider}/start")
async def oauth_start(provider: str, user_code: str = ""):
    _require_enabled()
    chosen = _provider(provider)
    state, (verifier, challenge) = secrets.token_urlsafe(24), oauth_login.pkce_pair()
    await cache._client.set(f"av:oauth:{state}", json.dumps({"provider": provider, "verifier": verifier,
                                                             "user_code": user_code[:16]}), ex=600)
    response = RedirectResponse(oauth_login.authorize_url(chosen, _redirect_uri(provider), state, challenge), 302)
    response.set_cookie(STATE_COOKIE, state, max_age=600, path="/api/account/oauth", httponly=True,
                        secure=public_url().startswith("https://"), samesite="lax")
    return response


async def _account_for_identity(db, provider: str, subject: str, email: str) -> DBAccount:
    known = (await db.execute(select(DBAccountIdentity).where(
        DBAccountIdentity.provider == provider, DBAccountIdentity.subject == subject))).scalar_one_or_none()
    if known is not None:
        return await db.get(DBAccount, known.account_id)
    account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
    if account is None:
        if not edition.is_cloud():
            raise _fail(403, "invite_required")
        account = DBAccount(email=email, locale="en")
        db.add(account)
    elif account.email_verified_at is None:
        # Whoever registered this address never proved it was theirs; their password must not survive.
        account.password_hash = None
        await db.flush()
        await _end_sessions(db, account.id)
    account.email_verified_at = account.email_verified_at or utcnow_naive()
    await db.flush()
    db.add(DBAccountIdentity(account_id=account.id, provider=provider, subject=subject, email=email))
    return account


@router.get("/api/account/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, state: str = "", code: str = "", db=Depends(platform_db)):
    chosen = _provider(provider)
    stored = await cache._client.getdel(f"av:oauth:{state}") if state else None
    if not stored or not code or not secrets.compare_digest(request.cookies.get(STATE_COOKIE, ""), state):
        raise _fail(400, "sign_in_expired")
    saved = json.loads(stored)
    if saved["provider"] != provider:
        raise _fail(400, "sign_in_expired")
    try:
        subject, email = await oauth_login.identify(chosen, code, saved["verifier"], _redirect_uri(provider))
    except oauth_login.OAuthError as exc:
        raise _fail(400, "sign_in_refused", message=str(exc))
    account = await _account_for_identity(db, provider, subject, email)
    once = _issue_token(db, "oauth_login", email, account.id)
    await db.commit()
    webui = os.environ.get("AV_WEBUI_URL", "http://localhost:3000").rstrip("/")
    extra = f"&user_code={quote(saved['user_code'])}" if saved["user_code"] else ""
    response = RedirectResponse(f"{webui}/account?oauth={quote(once)}{extra}", 302)
    response.delete_cookie(STATE_COOKIE, path="/api/account/oauth")
    return response


@router.post("/api/account/oauth/exchange")
async def oauth_exchange(request: Request, db=Depends(platform_db)):
    body = await _body(request)
    row = await _take_token(db, _text(body, "code"), "oauth_login")
    account = await db.get(DBAccount, row.account_id)
    if account is None:
        raise _fail(400, "invalid_or_expired_token")
    # A wrong two-step code rolls the claim back with the request, so the one-time code can be tried again.
    await _check_totp(account, body.get("totp"))
    tokens = await sign_in(db, account, request)
    _audit(db, account.id, "account.login", tokens["workspace"], {"method": "oauth"})
    await db.commit()
    return _token_response(request, tokens, bool(body.get("cookie")))


# ---------------------------------------------------------------------------
# Data export and deletion
# ---------------------------------------------------------------------------

@router.get("/api/account/export")
async def export(who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    identities = (await db.execute(select(DBAccountIdentity).where(DBAccountIdentity.account_id == account.id))
                  ).scalars().all()
    devices = (await db.execute(select(DBDevice).where(DBDevice.account_id == account.id))).scalars().all()
    stamp = lambda value: value.isoformat() if value else None  # noqa: E731
    return {"account": {"id": account.id, "email": account.email, "username": account.username,
                        "display_name": account.display_name, "created_at": stamp(account.created_at),
                        "email_verified_at": stamp(account.email_verified_at), "locale": account.locale},
            "sign_in_methods": [{"provider": i.provider, "email": i.email} for i in identities],
            "devices": [{"name": d.name, "first_seen": stamp(d.first_seen_at), "last_seen": stamp(d.last_seen_at)}
                        for d in devices],
            "workspaces": [{"id": t.id, "name": t.name, "username": u.username}
                           for u, t in await memberships(db, account.id)],
            "sessions": await sessions(who, db)}


async def _sole_owned(db, account_id: str) -> list[str]:
    """Workspaces this account alone owns while other people are in them."""
    stuck = []
    for user, tenant in await memberships(db, account_id):
        owners = (await db.execute(
            select(DBUser.id).join(DBRoleBinding, DBRoleBinding.subject_id == DBUser.id)
            .where(DBUser.tenant_id == tenant.id, DBUser.deleted_at.is_(None), DBRoleBinding.role_id == _ROLE_IDS["owner"],
                   DBRoleBinding.subject_type == "user"))).scalars().all()
        others = (await db.execute(select(func.count()).select_from(DBUser).where(
            DBUser.tenant_id == tenant.id, DBUser.deleted_at.is_(None), DBUser.id != user.id))).scalar()
        if others and owners == [user.id]:
            stuck.append(tenant.name)
    return stuck


@router.post("/api/account/delete")
async def request_deletion(request: Request, who=Depends(current), db=Depends(platform_db)):
    account = who[0]
    body = await _body(request)
    _throttle(account.id)
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise _fail(401, "invalid_credentials")
    stuck = await _sole_owned(db, account.id)
    if stuck:
        raise _fail(409, "hand_over_first", workspaces=stuck)
    account.deletion_requested_at = utcnow_naive()
    when = (account.deletion_requested_at + DELETION_DELAY).date().isoformat()
    if account.email and mailer.configured():
        mailer.queue(db, account.email, "account_deletion", account.locale, date=when, link=f"{public_url()}/")
    await _end_sessions(db, account.id)
    _audit(db, account.id, "account.deletion_requested", who[1].tenant_id)
    await db.commit()
    return {"status": "deletion_scheduled", "on": when}


async def purge_due_accounts(db, now=None) -> int:
    """Removes accounts whose 14 days are over; `db` must be a bypass session. Workspace users are soft-deleted, so
    history keeps its author name."""
    now = now or utcnow_naive()
    rows = (await db.execute(select(DBAccount).where(
        DBAccount.deletion_requested_at <= now - DELETION_DELAY))).scalars().all()
    purged = 0
    for account in rows:
        members = await memberships(db, account.id)
        if any([await holds.tenant_is_held(db, user.tenant_id) for user, _ in members]):
            account.suspended_at = account.suspended_at or now  # switched off; the data stays until the hold ends
            await _end_sessions(db, account.id)
            continue
        purged += 1
        for user, _ in members:
            user.deleted_at, user.status, user.email, user.display_name = now, "suspended", None, None
        await db.execute(delete(DBAccountIdentity).where(DBAccountIdentity.account_id == account.id))
        await db.execute(delete(DBEmailToken).where(DBEmailToken.account_id == account.id))
        account.email = account.username = account.password_hash = account.display_name = None
        account.totp_secret = account.totp_enabled_at = account.deletion_requested_at = None
        account.suspended_at = now
    await db.commit()
    return purged

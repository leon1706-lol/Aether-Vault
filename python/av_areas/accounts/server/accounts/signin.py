"""Sign-in, refresh, sign-out, sessions, workspaces, e-mail change and two-step codes."""
from __future__ import annotations

from urllib.parse import quote
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select
from av_core import passwords
from av_server import edition, entitlements, identity, mailer, sso_crypto
from av_server.models import DBAccount, DBSession, DBSpentRefreshToken, DBUser, utcnow_naive
from . import base
from .base import router

# ---------------------------------------------------------------------------
# Sign-in, refresh, sign-out
# ---------------------------------------------------------------------------

async def _check_totp(account: DBAccount, code) -> None:
    if account.totp_enabled_at is None:
        return
    if not code:
        raise base._fail(401, "totp_required")
    if not passwords.verify_totp(sso_crypto.decrypt_value(account.totp_secret), str(code)):
        raise base._fail(401, "invalid_totp")


@router.post("/api/account/login")
async def login(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    name = base._text(body, "login").strip()
    password = base._text(body, "password", limit=passwords.MAX_LENGTH)
    base._throttle(name)
    account = (await db.execute(select(DBAccount).where(
        or_(DBAccount.email == name.lower(), DBAccount.username == name)))).scalars().first()
    if not await passwords.verify_async(password, account.password_hash if account else None):
        base._audit(db, account.id if account else None, "account.login_failed", status_code=401)
        await db.commit()
        raise base._fail(401, "invalid_credentials")
    await _check_totp(account, body.get("totp"))
    tokens = await base.sign_in(db, account, request, body.get("workspace"))
    base._audit(db, account.id, "account.login", tokens["workspace"])
    await db.commit()
    return base._token_response(request, tokens, bool(body.get("cookie")))


@router.post("/api/account/refresh")
async def refresh(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    from_cookie = not body.get("refresh_token")
    raw = body.get("refresh_token") or request.cookies.get(base.REFRESH_COOKIE)
    if not raw or not isinstance(raw, str):
        raise base._fail(401, "sign_in_required")
    hashed = identity.hash_token(raw)
    session = (await db.execute(select(DBSession).where(DBSession.refresh_hash == hashed).with_for_update())
               ).scalar_one_or_none()
    if session is None:
        spent = await db.get(DBSpentRefreshToken, hashed)
        if spent is not None:  # someone kept a copy: end that sign-in for both
            account_id = (await db.execute(select(DBSession.account_id).where(DBSession.family == spent.family)
                                           .limit(1))).scalar_one_or_none()
            if account_id:
                await base._end_sessions(db, account_id, family=spent.family)
                base._audit(db, account_id, "account.refresh_reused", status_code=401)
                await db.commit()
        raise base._fail(401, "sign_in_required")
    account = await db.get(DBAccount, session.account_id)
    user = await db.get(DBUser, session.user_id)
    if (session.revoked_at is not None or session.issued_at + base.REFRESH_TTL <= utcnow_naive()
            or account is None or account.suspended_at is not None
            or user is None or user.deleted_at is not None or user.status != "active"):
        raise base._fail(401, "sign_in_required")
    db.add(DBSpentRefreshToken(token_hash=hashed, family=session.family))
    session.revoked_at, session.refresh_hash = utcnow_naive(), None
    identity.evict_cached([f"session:{session.token_hash}"])
    tokens = base._add_session(db, user, account.id, request, session.family)
    await db.commit()
    return base._token_response(request, tokens, from_cookie)


@router.post("/api/account/logout")
async def logout(who=Depends(base.current), db=Depends(base.platform_db)):
    account, session = who
    await base._end_sessions(db, account.id, family=session.family)
    base._audit(db, account.id, "account.logout", session.tenant_id)
    await db.commit()
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie(base.REFRESH_COOKIE, path="/api/account/refresh")
    return response


@router.get("/api/account/me")
async def me(who=Depends(base.current), db=Depends(base.platform_db)):
    account, session = who
    spaces = await base.memberships(db, account.id)
    return {"id": account.id, "email": account.email, "username": account.username,
            "display_name": account.display_name, "email_verified": account.email_verified_at is not None,
            "two_step": account.totp_enabled_at is not None, "platform_role": account.platform_role,
            "workspace": session.tenant_id,
            "workspaces": [{"id": t.id, "name": t.name, "slug": t.slug,
                            "plan": (entitlements.of(t.settings) or {}).get("plan")} for _, t in spaces]}


@router.get("/api/account/sessions")
async def sessions(who=Depends(base.current), db=Depends(base.platform_db)):
    account, session = who
    rows = (await db.execute(select(DBSession).where(
        DBSession.account_id == account.id, DBSession.revoked_at.is_(None), DBSession.refresh_hash.is_not(None),
        DBSession.issued_at > utcnow_naive() - base.REFRESH_TTL).order_by(DBSession.issued_at.desc()))).scalars().all()
    return [{"id": r.family, "last_used": r.issued_at.isoformat(), "ip": r.ip, "device": r.user_agent,
             "current": r.family == session.family} for r in rows]


@router.delete("/api/account/sessions/{family}")
async def end_session(family: str, who=Depends(base.current), db=Depends(base.platform_db)):
    await base._end_sessions(db, who[0].id, family=family)
    base._audit(db, who[0].id, "account.session_ended", who[1].tenant_id)
    await db.commit()
    return {"status": "ended"}


@router.get("/api/account/workspaces")
async def workspaces(who=Depends(base.current), db=Depends(base.platform_db)):
    return [{"id": t.id, "name": t.name, "slug": t.slug, "current": t.id == who[1].tenant_id}
            for _, t in await base.memberships(db, who[0].id)]


@router.post("/api/account/workspaces/switch")
async def switch_workspace(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account, session = who
    tenant_id = base._text(await base._body(request), "workspace")
    match = [u for u, _ in await base.memberships(db, account.id) if u.tenant_id == tenant_id]
    if not match:
        raise base._fail(404, "not_a_member")
    family = session.family
    await base._end_sessions(db, account.id, family=family)
    tokens = base._add_session(db, match[0], account.id, request)
    base._audit(db, account.id, "account.switch_workspace", tenant_id)
    await db.commit()
    return base._token_response(request, tokens, False)


@router.post("/api/account/email/change")
async def email_change(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account, session = who
    body = await base._body(request)
    email = base._email(body)
    base._throttle(account.id)
    if not mailer.configured():
        raise base._fail(503, "email_not_configured")
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise base._fail(401, "invalid_credentials")
    taken = (await db.execute(select(DBAccount.id).where(DBAccount.email == email))).scalar_one_or_none()
    if not taken:
        raw = base._issue_token(db, "email_change", email, account.id, {"family": session.family})
        mailer.queue(db, email, "email_change", account.locale, link=base._link("change", raw))
    if account.email:
        reset = base._issue_token(db, "password_reset", account.email, account.id)
        mailer.queue(db, account.email, "email_change_notice", account.locale, new_email=email, link=base._link("reset", reset))
    base._audit(db, account.id, "account.email_change_requested", session.tenant_id)
    await db.commit()
    return {"status": "check_email"}


# ---------------------------------------------------------------------------
# Two-step codes
# ---------------------------------------------------------------------------

@router.post("/api/account/totp/setup")
async def totp_setup(who=Depends(base.current), db=Depends(base.platform_db)):
    account = who[0]
    if account.totp_enabled_at is not None:
        raise base._fail(409, "two_step_already_on")
    secret = passwords.new_totp_secret()
    stored = sso_crypto.encrypt_value(secret)
    if stored == secret:
        raise base._fail(503, "secret_key_missing", message="set AV_SECRET_KEY on the server first")
    account.totp_secret = stored
    base._audit(db, account.id, "account.two_step_setup", who[1].tenant_id)
    await db.commit()
    label = quote(account.email or account.username or account.id)
    return {"secret": secret, "url": f"otpauth://totp/Aether-Vault:{label}?secret={secret}&issuer=Aether-Vault"}


@router.post("/api/account/totp/enable")
async def totp_enable(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account = who[0]
    code = base._text(await base._body(request), "code")
    base._throttle(account.id)
    if not account.totp_secret or not passwords.verify_totp(sso_crypto.decrypt_value(account.totp_secret), code):
        raise base._fail(400, "invalid_totp")
    account.totp_enabled_at = utcnow_naive()
    base._audit(db, account.id, "account.two_step_on", who[1].tenant_id)
    await db.commit()
    identity.evict_cached(None)  # staff routes read this flag from the cached session
    return {"status": "two_step_on"}


@router.post("/api/account/totp/disable")
async def totp_disable(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account = who[0]
    body = await base._body(request)
    base._throttle(account.id)
    if edition.is_cloud() and account.platform_role:
        raise base._fail(403, "two_step_required_for_staff")
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise base._fail(401, "invalid_credentials")
    await _check_totp(account, body.get("code"))
    account.totp_secret = account.totp_enabled_at = None
    base._audit(db, account.id, "account.two_step_off", who[1].tenant_id)
    await db.commit()
    return {"status": "two_step_off"}

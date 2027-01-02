"""Sign-up, verification, password reset and the page behind a mailed link."""
from __future__ import annotations

import html
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, or_, select
from av_core import passwords
from av_server import edition, entitlements, identity, mailer, oauth_login
from av_server.models import DEFAULT_TENANT_ID, DBAccount, DBTenant, DBUser, DBWorkspaceInvite, utcnow_naive
from . import base
from .base import router

# ---------------------------------------------------------------------------
# Sign-up and verification
# ---------------------------------------------------------------------------

@router.get("/api/account/options")
async def options():
    """What a sign-in screen can offer; answers even when accounts are off."""
    return {"enabled": base.enabled(), "edition": "cloud" if edition.is_cloud() else "selfhosted",
            "email_configured": mailer.configured(), "oauth": oauth_login.enabled_providers()}


async def _invite_for(db, code: str) -> DBWorkspaceInvite:
    row = (await db.execute(select(DBWorkspaceInvite).where(
        DBWorkspaceInvite.code_hash == identity.hash_token(code)).with_for_update())).scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at <= utcnow_naive() or row.uses >= row.max_uses:
        raise base._fail(400, "invalid_or_expired_invite")
    return row


async def _first_owner_allowed(db) -> bool:
    return not (await db.execute(select(func.count()).select_from(DBUser).where(
        DBUser.tenant_id == DEFAULT_TENANT_ID))).scalar()


@router.post("/api/account/signup")
async def signup(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    password = base._new_password(body)
    email = base._email(body, required=edition.is_cloud())
    username = base._text(body, "username", required=False).strip()
    code = base._text(body, "code", required=False).strip()
    if not email and not base._USERNAME.match(username):
        raise base._fail(422, "invalid_field", field="username")
    if username and not base._USERNAME.match(username):
        raise base._fail(422, "invalid_field", field="username")
    base._throttle(email or username)
    if edition.is_cloud() and not mailer.configured():
        raise base._fail(503, "email_not_configured")
    invite = await _invite_for(db, code) if code else None
    if invite is not None and invite.email and invite.email != email:
        raise base._fail(400, "invalid_or_expired_invite")
    first_owner = False
    if not edition.is_cloud() and invite is None:
        await db.execute(select(DBTenant.id).where(DBTenant.id == DEFAULT_TENANT_ID).with_for_update())
        if not await _first_owner_allowed(db):
            raise base._fail(403, "invite_required")
        first_owner = True
    # Hash before looking anything up, so a taken and a free address take the same time.
    password_hash = await passwords.hash_async(password)
    same = [DBAccount.email == email] if email else []
    same += [DBAccount.username == username] if username else []
    existing = (await db.execute(select(DBAccount).where(or_(*same)))).scalars().first()
    proven = invite is not None and invite.email == email and bool(email)
    if existing is not None:
        if email and existing.email == email and mailer.configured():
            raw = base._issue_token(db, "password_reset", email, existing.id)
            mailer.queue(db, email, "already_registered", existing.locale, link=base._link("reset", raw))
            await db.commit()
        elif not edition.is_cloud():
            raise base._fail(409, "name_taken")
        return {"status": "check_email"}
    account = DBAccount(email=email or None, username=username or None, password_hash=password_hash,
                        display_name=base._text(body, "display_name", required=False, limit=80) or None,
                        locale=base._locale(body), email_verified_at=utcnow_naive() if proven else None)
    db.add(account)
    await db.flush()
    if first_owner:
        tenant = await db.get(DBTenant, DEFAULT_TENANT_ID)
        if entitlements.of(tenant.settings) is None:
            tenant.settings = {**(tenant.settings or {}), **base._plan_settings("cooperation")}
            await db.flush()
        await base.add_member(db, account, DEFAULT_TENANT_ID, "owner")
    elif invite is not None:
        await base.add_member(db, account, invite.tenant_id, invite.role)
        invite.uses += 1
    if email and not proven and mailer.configured():
        raw = base._issue_token(db, "verify_email", email, account.id)
        mailer.queue(db, email, "verify_email", account.locale, link=base._link("verify", raw))
    base._audit(db, account.id, "account.signup", DEFAULT_TENANT_ID if first_owner else invite and invite.tenant_id)
    await db.commit()
    return {"status": "check_email" if edition.is_cloud() else "created"}


async def _verify(db, token: str) -> dict:
    row = await base._take_token(db, token, "verify_email")
    account = await db.get(DBAccount, row.account_id)
    if account is None or account.email != row.email:
        raise base._fail(400, "invalid_or_expired_token")
    account.email_verified_at = utcnow_naive()
    await db.commit()
    return {"status": "verified"}


async def _change_email(db, token: str) -> dict:
    row = await base._take_token(db, token, "email_change")
    account = await db.get(DBAccount, row.account_id)
    clash = (await db.execute(select(DBAccount.id).where(DBAccount.email == row.email))).scalar_one_or_none()
    if account is None or (clash and clash != account.id):
        raise base._fail(400, "invalid_or_expired_token")
    account.email, account.email_verified_at = row.email, utcnow_naive()
    for user, _ in await base.memberships(db, account.id):
        user.email = row.email
    await base._end_sessions(db, account.id, keep_family=(row.payload or {}).get("family"))
    await db.commit()
    return {"status": "email_changed"}


async def _reset(db, token: str, password: str) -> dict:
    row = await base._take_token(db, token, "password_reset")
    account = await db.get(DBAccount, row.account_id)
    if account is None or account.email != row.email:
        raise base._fail(400, "invalid_or_expired_token")
    account.password_hash = await passwords.hash_async(password)
    account.email_verified_at = account.email_verified_at or utcnow_naive()  # the mail reached its owner
    await base._end_sessions(db, account.id)
    await db.commit()
    return {"status": "password_set"}


@router.post("/api/account/verify-email")
async def verify_email(request: Request, db=Depends(base.platform_db)):
    token = base._text(await base._body(request), "token")
    base._audit(db, None, "account.verify_email")
    return await _verify(db, token)


@router.post("/api/account/password/forgot")
async def password_forgot(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    email = base._email(body)
    base._throttle(email)
    if not mailer.configured():
        raise base._fail(503, "email_not_configured")
    account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
    if account is not None:
        raw = base._issue_token(db, "password_reset", email, account.id)
        mailer.queue(db, email, "password_reset", account.locale, link=base._link("reset", raw))
        base._audit(db, account.id, "account.password_forgot")
        await db.commit()
    return {"status": "check_email"}


@router.post("/api/account/password/reset")
async def password_reset(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    token, password = base._text(body, "token"), base._new_password(body)
    base._audit(db, None, "account.password_reset")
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
        base._require_enabled()
    if purpose not in _FORMS or not token:
        return _page("This link is not valid", "", 400)
    title, fields = _FORMS[purpose]
    hidden = (f'<input type="hidden" name="purpose" value="{html.escape(purpose)}">'
              f'<input type="hidden" name="token" value="{html.escape(token)}">')
    return _page(title, f'<form method="post" action="/api/account/confirm">{hidden}{fields}'
                        '<button type="submit">Confirm</button></form>')


@router.post("/api/account/confirm")
async def confirm(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    purpose, token = body.get("purpose"), base._text(body, "token")
    if purpose in _FORMS:
        base._audit(db, None, f"account.confirm_{purpose}")  # rolled back with the request when the link is refused
    try:
        if purpose == "price_accept":
            from av_areas.accounts.server import price_book

            await price_book.accept(db, token)
        elif purpose == "owner_reset":
            from av_areas.accounts.server import platform_admin

            await platform_admin.approve_reset(db, token)
        elif purpose == "verify":
            await _verify(db, token)
        elif purpose == "change":
            await _change_email(db, token)
        elif purpose == "reset":
            await _reset(db, token, base._new_password(body))
        elif purpose == "invite":
            invite = await _invite_for(db, token)
            if base._email(body) != invite.email:
                raise base._fail(400, "invalid_or_expired_invite")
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
        account = DBAccount(email=invite.email, password_hash=await passwords.hash_async(base._new_password(body)),
                            email_verified_at=utcnow_naive(), locale="en")
        db.add(account)
        await db.flush()
    elif not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise base._fail(401, "invalid_credentials")
    await base.add_member(db, account, invite.tenant_id, invite.role)
    invite.uses += 1
    await db.commit()

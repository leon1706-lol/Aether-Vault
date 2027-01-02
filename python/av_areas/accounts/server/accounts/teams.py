"""Invitations, a workspace's sign-in providers, the browser sign-in and GitHub and Google."""
from __future__ import annotations

import json
import os
import secrets
from urllib.parse import quote
from fastapi import Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from av_server import authz, device_flow, edition, entitlements, identity, mailer, oauth_login
from av_server.models import DBAccount, DBAccountIdentity, DBRole, DBSession, DBSsoProvider, DBTenant, DBUser, DBWorkspaceInvite, utcnow_naive
from av_server.redis_cache import cache
from . import base, registration, signin
from .base import router

# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

def _may_manage_users(request: Request, account_session: DBSession) -> list[str]:
    principal = getattr(request.state, "principal", None)
    scopes = getattr(request.state, "scopes", None) or []
    if principal is None or principal.tenant_id != account_session.tenant_id:
        raise base._fail(403, "scope_denied", required_scope="user:write")
    if "*" not in scopes and "user:write" not in scopes:
        raise base._fail(403, "scope_denied", required_scope="user:write")
    return scopes


@router.post("/api/account/invites")
async def create_invite(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    """An email invitation, or without `email` a join code for up to `max_uses` people."""
    account, session = who
    scopes = _may_manage_users(request, session)
    body = await base._body(request)
    email = base._email(body, required=False)
    role = body.get("role") or "maintainer"
    if role not in base._ROLE_IDS:
        raise base._fail(422, "invalid_field", field="role")
    permissions = (await db.execute(select(DBRole.permissions).where(DBRole.id == base._ROLE_IDS[role]))).scalar_one()
    if not authz.can_grant(scopes, permissions):
        raise base._fail(403, "grant_exceeds_creator")
    uses = 1 if email else body.get("max_uses", 2)
    if not isinstance(uses, int) or isinstance(uses, bool) or not 1 <= uses <= 100:
        raise base._fail(422, "invalid_field", field="max_uses")
    if email and not mailer.configured():
        raise base._fail(503, "email_not_configured")
    await entitlements.require_seat(db, session.tenant_id)
    code = secrets.token_urlsafe(9)
    row = DBWorkspaceInvite(tenant_id=session.tenant_id, email=email or None, code_hash=identity.hash_token(code),
                            role=role, max_uses=uses, expires_at=utcnow_naive() + base.INVITE_TTL,
                            created_by=account.id)
    db.add(row)
    if email:
        tenant = await db.get(DBTenant, session.tenant_id)
        mailer.queue(db, email, "invite", base._locale(body), inviter=account.display_name or account.email or account.username,
                     workspace=tenant.name, link=base._link("invite", code))
    base._audit(db, account.id, "workspace.invite", session.tenant_id, {"invite_id": row.id, "role": role, "uses": uses})
    await db.commit()
    return {"id": row.id, "expires_at": row.expires_at.isoformat(), **({} if email else {"code": code})}


@router.get("/api/account/invites")
async def list_invites(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    _may_manage_users(request, who[1])
    rows = (await db.execute(select(DBWorkspaceInvite).where(
        DBWorkspaceInvite.tenant_id == who[1].tenant_id, DBWorkspaceInvite.revoked_at.is_(None),
        DBWorkspaceInvite.expires_at > utcnow_naive(), DBWorkspaceInvite.uses < DBWorkspaceInvite.max_uses))
    ).scalars().all()
    return [{"id": r.id, "email": r.email, "role": r.role, "uses": r.uses, "max_uses": r.max_uses,
             "expires_at": r.expires_at.isoformat()} for r in rows]


@router.delete("/api/account/invites/{invite_id}")
async def revoke_invite(invite_id: str, request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    _may_manage_users(request, who[1])
    result = await db.execute(update(DBWorkspaceInvite).where(
        DBWorkspaceInvite.id == invite_id, DBWorkspaceInvite.tenant_id == who[1].tenant_id)
        .values(revoked_at=utcnow_naive()))
    if not result.rowcount:
        raise base._fail(404, "not_found")
    base._audit(db, who[0].id, "workspace.invite_revoked", who[1].tenant_id, {"invite_id": invite_id})
    await db.commit()
    return {"status": "revoked"}


@router.post("/api/account/join")
async def join(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account = who[0]
    code = base._text(await base._body(request), "code").strip()
    base._throttle(account.id)
    invite = await registration._invite_for(db, code)
    if invite.email and (invite.email != account.email or account.email_verified_at is None):
        raise base._fail(400, "invalid_or_expired_invite")
    await base.add_member(db, account, invite.tenant_id, invite.role)
    invite.uses += 1
    base._audit(db, account.id, "workspace.join", invite.tenant_id)
    await db.commit()
    return {"status": "joined", "workspace": invite.tenant_id}


# ---------------------------------------------------------------------------
# SSO for a workspace, and the browser sign-in the desktop app and CLI use
# ---------------------------------------------------------------------------

@router.get("/api/account/sso-options")
async def sso_options(workspace: str = "", db=Depends(base.platform_db)):
    """A workspace's sign-in providers by name; `GET /api/sso-providers` itself needs admin rights."""
    rows = (await db.execute(
        select(DBSsoProvider.id, DBSsoProvider.name, DBSsoProvider.kind)
        .join(DBTenant, DBTenant.id == DBSsoProvider.tenant_id)
        .where(DBTenant.slug == workspace, DBTenant.status == "active", DBSsoProvider.enabled.is_(True)))).all()
    return [{"id": i, "name": n, "kind": k} for i, n, k in rows]


DEVICE_TTL, DEVICE_INTERVAL = 600, 3


@router.post("/api/account/device/code")
async def device_code():
    base._require_enabled()
    result = await device_flow.create("account", DEVICE_TTL)
    webui = os.environ.get("AV_WEBUI_URL", "http://localhost:3000").rstrip("/")
    return {"device_code": result["device_code"], "user_code": result["user_code"],
            "verification_uri": f"{webui}/device?user_code={result['user_code']}",
            "expires_in": DEVICE_TTL, "interval": DEVICE_INTERVAL}


@router.post("/api/account/device/approve")
async def device_approve(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    """The signed-in browser confirms the code shown by the app; the app gets its own sign-in."""
    account, session = who
    user_code = base._text(await base._body(request), "user_code").strip().upper()
    base._throttle(account.id)
    pending = await device_flow.lookup_by_user_code(user_code)
    if pending is None or pending.get("provider_id") != "account" or pending.get("status") != "pending":
        raise base._fail(404, "unknown_or_expired_code")
    tokens = base._add_session(db, await db.get(DBUser, session.user_id), account.id, request)
    base._audit(db, account.id, "account.device_approved", session.tenant_id)
    await db.commit()
    await device_flow.approve(user_code, json.dumps(tokens))
    return {"status": "approved"}


@router.post("/api/account/device/token")
async def device_token(request: Request):
    base._require_enabled()
    code = base._text(await base._body(request), "device_code")
    status, tokens = await device_flow.poll(code)
    if status != "approved":
        raise base._fail(400, "authorization_pending" if status == "pending" else "expired_token")
    return json.loads(tokens)


# ---------------------------------------------------------------------------
# GitHub and Google
# ---------------------------------------------------------------------------

def _provider(name: str) -> oauth_login.Provider:
    provider = oauth_login.PROVIDERS.get(name)
    if provider is None or not provider.enabled:
        raise base._fail(404, "sign_in_method_off")
    return provider


def _redirect_uri(name: str) -> str:
    return f"{base.public_url()}/api/account/oauth/{name}/callback"


@router.get("/api/account/oauth/{provider}/start")
async def oauth_start(provider: str, user_code: str = ""):
    base._require_enabled()
    chosen = _provider(provider)
    state, (verifier, challenge) = secrets.token_urlsafe(24), oauth_login.pkce_pair()
    await cache._client.set(f"av:oauth:{state}", json.dumps({"provider": provider, "verifier": verifier,
                                                             "user_code": user_code[:16]}), ex=600)
    response = RedirectResponse(oauth_login.authorize_url(chosen, _redirect_uri(provider), state, challenge), 302)
    response.set_cookie(base.STATE_COOKIE, state, max_age=600, path="/api/account/oauth", httponly=True,
                        secure=base.public_url().startswith("https://"), samesite="lax")
    return response


async def _account_for_identity(db, provider: str, subject: str, email: str) -> DBAccount:
    known = (await db.execute(select(DBAccountIdentity).where(
        DBAccountIdentity.provider == provider, DBAccountIdentity.subject == subject))).scalar_one_or_none()
    if known is not None:
        return await db.get(DBAccount, known.account_id)
    account = (await db.execute(select(DBAccount).where(DBAccount.email == email))).scalar_one_or_none()
    if account is None:
        if not edition.is_cloud():
            raise base._fail(403, "invite_required")
        account = DBAccount(email=email, locale="en")
        db.add(account)
    elif account.email_verified_at is None:
        # Whoever registered this address never proved it was theirs; their password must not survive.
        account.password_hash = None
        await db.flush()
        await base._end_sessions(db, account.id)
    account.email_verified_at = account.email_verified_at or utcnow_naive()
    await db.flush()
    db.add(DBAccountIdentity(account_id=account.id, provider=provider, subject=subject, email=email))
    return account


@router.get("/api/account/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, state: str = "", code: str = "", db=Depends(base.platform_db)):
    chosen = _provider(provider)
    stored = await cache._client.getdel(f"av:oauth:{state}") if state else None
    if not stored or not code or not secrets.compare_digest(request.cookies.get(base.STATE_COOKIE, ""), state):
        raise base._fail(400, "sign_in_expired")
    saved = json.loads(stored)
    if saved["provider"] != provider:
        raise base._fail(400, "sign_in_expired")
    try:
        subject, email = await oauth_login.identify(chosen, code, saved["verifier"], _redirect_uri(provider))
    except oauth_login.OAuthError as exc:
        raise base._fail(400, "sign_in_refused", message=str(exc))
    account = await _account_for_identity(db, provider, subject, email)
    once = base._issue_token(db, "oauth_login", email, account.id)
    await db.commit()
    webui = os.environ.get("AV_WEBUI_URL", "http://localhost:3000").rstrip("/")
    extra = f"&user_code={quote(saved['user_code'])}" if saved["user_code"] else ""
    response = RedirectResponse(f"{webui}/account?oauth={quote(once)}{extra}", 302)
    response.delete_cookie(base.STATE_COOKIE, path="/api/account/oauth")
    return response


@router.post("/api/account/oauth/exchange")
async def oauth_exchange(request: Request, db=Depends(base.platform_db)):
    body = await base._body(request)
    row = await base._take_token(db, base._text(body, "code"), "oauth_login")
    account = await db.get(DBAccount, row.account_id)
    if account is None:
        raise base._fail(400, "invalid_or_expired_token")
    # A wrong two-step code rolls the claim back with the request, so the one-time code can be tried again.
    await signin._check_totp(account, body.get("totp"))
    tokens = await base.sign_in(db, account, request)
    base._audit(db, account.id, "account.login", tokens["workspace"], {"method": "oauth"})
    await db.commit()
    return base._token_response(request, tokens, bool(body.get("cookie")))

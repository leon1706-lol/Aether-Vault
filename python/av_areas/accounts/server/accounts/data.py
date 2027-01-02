"""Export and deletion of an account's data."""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy import delete, func, select
from av_core import passwords
from av_server import holds, mailer
from av_server.models import DBAccount, DBAccountIdentity, DBDevice, DBEmailToken, DBRoleBinding, DBUser, utcnow_naive
from . import base, signin
from .base import router

# ---------------------------------------------------------------------------
# Data export and deletion
# ---------------------------------------------------------------------------

@router.get("/api/account/export")
async def export(who=Depends(base.current), db=Depends(base.platform_db)):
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
                           for u, t in await base.memberships(db, account.id)],
            "sessions": await signin.sessions(who, db)}


async def _sole_owned(db, account_id: str) -> list[str]:
    """Workspaces this account alone owns while other people are in them."""
    stuck = []
    for user, tenant in await base.memberships(db, account_id):
        owners = (await db.execute(
            select(DBUser.id).join(DBRoleBinding, DBRoleBinding.subject_id == DBUser.id)
            .where(DBUser.tenant_id == tenant.id, DBUser.deleted_at.is_(None), DBRoleBinding.role_id == base._ROLE_IDS["owner"],
                   DBRoleBinding.subject_type == "user"))).scalars().all()
        others = (await db.execute(select(func.count()).select_from(DBUser).where(
            DBUser.tenant_id == tenant.id, DBUser.deleted_at.is_(None), DBUser.id != user.id))).scalar()
        if others and owners == [user.id]:
            stuck.append(tenant.name)
    return stuck


@router.post("/api/account/delete")
async def request_deletion(request: Request, who=Depends(base.current), db=Depends(base.platform_db)):
    account = who[0]
    body = await base._body(request)
    base._throttle(account.id)
    if account.password_hash and not await passwords.verify_async(str(body.get("password", "")), account.password_hash):
        raise base._fail(401, "invalid_credentials")
    stuck = await _sole_owned(db, account.id)
    if stuck:
        raise base._fail(409, "hand_over_first", workspaces=stuck)
    account.deletion_requested_at = utcnow_naive()
    when = (account.deletion_requested_at + base.DELETION_DELAY).date().isoformat()
    if account.email and mailer.configured():
        mailer.queue(db, account.email, "account_deletion", account.locale, date=when, link=f"{base.public_url()}/")
    await base._end_sessions(db, account.id)
    base._audit(db, account.id, "account.deletion_requested", who[1].tenant_id)
    await db.commit()
    return {"status": "deletion_scheduled", "on": when}


async def purge_due_accounts(db, now=None) -> int:
    """Removes accounts whose 14 days are over; `db` must be a bypass session. Workspace users are soft-deleted, so
    history keeps its author name."""
    now = now or utcnow_naive()
    rows = (await db.execute(select(DBAccount).where(
        DBAccount.deletion_requested_at <= now - base.DELETION_DELAY))).scalars().all()
    purged = 0
    for account in rows:
        members = await base.memberships(db, account.id)
        if any([await holds.tenant_is_held(db, user.tenant_id) for user, _ in members]):
            account.suspended_at = account.suspended_at or now  # switched off; the data stays until the hold ends
            await base._end_sessions(db, account.id)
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

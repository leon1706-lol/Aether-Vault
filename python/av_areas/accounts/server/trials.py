"""The 14-day Team trial: one per verified account and per device, then read-only, and in the cloud the data is
deleted 90 days later after three reminders."""
from __future__ import annotations

import logging
import re
import shutil
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, or_, select, text, update

from av_core import pricing
from av_areas.accounts.server import accounts
from av_server import edition, holds, mailer, models, plan_rules, plan_state
from av_server.models import (
    DEFAULT_TENANT_ID,
    DBDevice,
    DBRoleBinding,
    DBTenant,
    DBTrial,
    DBUser,
    utcnow_naive,
)

logger = logging.getLogger(__name__)
router = APIRouter()

REMINDER_DAYS = (10, 13)
PURGE_WARNINGS = (30, 7, 1)
DEVICE_HASH_DAYS = 730
_HASH = re.compile(r"^[a-f0-9]{64}$")
_LOCK_KEY = 881736452903

#: What goes when a cloud workspace's data is deleted, children first. Accounts, members, invoices, licenses,
#: support tickets and the audit log stay.
_PURGE_MODELS = (
    "DBObjectLocation", "DBStorageBackend", "DBMention", "DBComment", "DBAlertRule", "DBPublicPage", "DBTrashItem",
    "DBWebhookDelivery", "DBWebhook", "DBEvent", "DBRunCommit", "DBRun", "DBActionLog", "DBToolManifest",
    "DBSandboxJob", "DBBlackboardEntry", "DBCritique", "DBReview", "DBLessons", "DBStrategyEntry", "DBCausalLink",
    "DBBudget", "DBPlan", "DBTask", "DBEvalAdapter", "DBEvalResult", "DBEvalSuite", "DBProjectFreeze",
    "DBCanaryResult", "DBPolicyPack", "DBChangeSet", "DBImproverVersion", "DBRef", "DBCommit", "DBTree", "DBObject",
    "DBProject",
)


async def _owner_emails(db, tenant_id: str) -> list[tuple[str, str]]:
    rows = await db.execute(
        select(models.DBAccount.email, models.DBAccount.locale)
        .join(DBUser, DBUser.account_id == models.DBAccount.id)
        .join(DBRoleBinding, DBRoleBinding.subject_id == DBUser.id)
        .where(DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None), DBRoleBinding.role_id == "role-owner",
               DBRoleBinding.subject_type == "user", models.DBAccount.email.is_not(None)))
    return [(email, locale) for email, locale in rows.all()]


async def _mail_owners(db, tenant_id: str, template: str, **values: str) -> None:
    for email, locale in await _owner_emails(db, tenant_id):
        mailer.queue(db, email, template, locale, link=f"{accounts.public_url()}/", **values)


async def start(db, account, tenant_id: str, machine_hash: str | None, mac_hash: str | None,
                now: datetime | None = None) -> DBTrial:
    """Raises 403 when the address is unproven, the device unreadable, or a trial was already used."""
    now = now or utcnow_naive()
    accounts.require_verified(account)
    hashes = [h for h in (machine_hash, mac_hash) if h]
    if not hashes or not all(_HASH.match(h) for h in hashes):
        raise accounts._fail(422, "device_unreadable", message="contact support to start a trial")
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})  # two starts at once
    same = [DBTrial.account_id == account.id, DBTrial.workspace_id == tenant_id]
    same += [DBTrial.machine_hash == machine_hash] if machine_hash else []
    same += [DBTrial.mac_hash == mac_hash] if mac_hash else []
    if (await db.execute(select(DBTrial.id).where(or_(*same), DBTrial.reset_at.is_(None)).limit(1))).first():
        raise accounts._fail(403, "trial_already_used")
    sources, _ = await plan_state.sources_of(db, tenant_id, now)
    if sources:
        raise accounts._fail(409, "already_has_a_plan")
    rules = pricing.load_catalog()["trial"]
    trial = DBTrial(account_id=account.id, workspace_id=tenant_id, machine_hash=machine_hash, mac_hash=mac_hash,
                    started_at=now, ends_at=now + timedelta(days=rules["days"]), reminded=[])
    db.add(trial)
    db.add(DBDevice(account_id=account.id, machine_hash=machine_hash, mac_hash=mac_hash, first_seen_at=now,
                    last_seen_at=now))
    await db.flush()
    await plan_state.apply(db, tenant_id, now)
    return trial


async def remind(db, now: datetime | None = None) -> int:
    """Mails on day 10 and day 13, once each."""
    now = now or utcnow_naive()
    sent = 0
    trials = (await db.execute(select(DBTrial).where(DBTrial.ends_at > now, DBTrial.reset_at.is_(None)))).scalars().all()
    for trial in trials:
        day = (now - trial.started_at).days
        due = [d for d in REMINDER_DAYS if day >= d and d not in (trial.reminded or [])]
        if due:
            await _mail_owners(db, trial.workspace_id, "trial_reminder", date=trial.ends_at.date().isoformat())
            trial.reminded = (trial.reminded or []) + due
            sent += 1
    return sent


async def refresh_states(db, now: datetime | None = None) -> int:
    """Puts ended trials, licenses and subscriptions into the workspaces' entitlements."""
    now = now or utcnow_naive()
    ids = set((await db.execute(select(DBTrial.workspace_id))).scalars().all())
    ids |= set((await db.execute(select(models.DBLicense.tenant_id))).scalars().all())
    ids |= set((await db.execute(select(models.DBSubscription.tenant_id))).scalars().all())
    for tenant_id in ids:
        await plan_state.apply(db, tenant_id, now)
    return len(ids)


async def _lapsed_since(db, tenant_id: str, now: datetime) -> datetime | None:
    """When the workspace's last source stopped allowing writes, or None while one still does."""
    sources, _ = await plan_state.sources_of(db, tenant_id, now)
    catalog = pricing.load_catalog()
    if not sources or any(plan_rules.access_state(s, now, catalog) in (plan_rules.ACTIVE, plan_rules.GRACE)
                          for s in sources):
        return None
    ends = []
    for source in sources:
        if source.ends_at is not None:
            grace = 0 if source.kind == "subscription" else catalog["grace_days"][source.kind]
            ends.append(source.ends_at + timedelta(days=grace))
        if source.failed_at is not None:
            ends.append(source.failed_at + timedelta(days=catalog["grace_days"]["subscription"]))
    return max(ends) if ends else None


async def delete_workspace_data(db, tenant_id: str, objects_dir) -> None:
    if await holds.tenant_is_held(db, tenant_id):
        return
    for name in _PURGE_MODELS:
        model = getattr(models, name)
        await db.execute(delete(model).where(model.tenant_id == tenant_id))
    await db.execute(update(models.DBTenantUsage).where(models.DBTenantUsage.tenant_id == tenant_id).values(bytes=0))
    if objects_dir is not None and re.fullmatch(r"[A-Za-z0-9-]+", tenant_id):
        shutil.rmtree(objects_dir / tenant_id, ignore_errors=True)


async def expire_cloud_data(db, objects_dir, now: datetime | None = None) -> list[str]:
    """Cloud only. Warns 30, 7 and 1 day before the 90 read-only days end; deletes only after the last warning
    has been out for a day. Returns the workspaces deleted."""
    if not edition.is_cloud():
        return []
    now = now or utcnow_naive()
    keep = pricing.load_catalog()["read_only_days"]
    deleted = []
    tenants = (await db.execute(select(DBTenant).where(DBTenant.id != DEFAULT_TENANT_ID))).scalars().all()
    for tenant in tenants:
        settings = dict(tenant.settings or {})
        since = await _lapsed_since(db, tenant.id, now)
        if since is None:
            if settings.pop("purge", None) is not None:
                tenant.settings = settings
            continue
        state = dict(settings.get("purge") or {})
        if state.get("done") or await holds.tenant_is_held(db, tenant.id):
            continue
        due = since + timedelta(days=keep)
        warned = list(state.get("warned", []))
        left = (due - now).days
        wanted = [d for d in PURGE_WARNINGS if left <= d and d not in warned]
        if wanted:
            planned = max(due, now + timedelta(days=min(wanted)))
            await _mail_owners(db, tenant.id, "data_deletion", date=planned.date().isoformat())
            state = {"warned": warned + wanted, "not_before": planned.isoformat()}
        elif PURGE_WARNINGS[-1] in warned and now >= due and now.isoformat() >= state.get("not_before", ""):
            await delete_workspace_data(db, tenant.id, objects_dir)
            state = {**state, "done": now.isoformat()}
            deleted.append(tenant.id)
            logger.warning("deleted the cloud data of workspace %s after the read-only period", tenant.id)
        tenant.settings = {**settings, "purge": state}
    return deleted


async def forget_old_devices(db, now: datetime | None = None) -> None:
    cutoff = (now or utcnow_naive()) - timedelta(days=DEVICE_HASH_DAYS)
    for model, stamp in ((DBTrial, DBTrial.started_at), (DBDevice, DBDevice.last_seen_at)):
        await db.execute(update(model).where(stamp < cutoff).values(machine_hash=None, mac_hash=None))


def _owns(request: Request, session) -> None:
    scopes = getattr(request.state, "scopes", None) or []
    if "*" not in scopes and "admin" not in scopes:
        raise accounts._fail(403, "scope_denied", required_scope="admin")


@router.post("/api/account/trial")
async def start_trial(request: Request, who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    account, session = who
    _owns(request, session)
    body = await accounts._body(request)
    trial = await start(db, account, session.tenant_id, body.get("machine_hash"), body.get("mac_hash"))
    accounts._audit(db, account.id, "trial.start", session.tenant_id)
    await db.commit()
    plan_state.forget(session.tenant_id)
    return {"status": "started", "plan": pricing.load_catalog()["trial"]["plan"], "ends_at": trial.ends_at.isoformat()}


@router.get("/api/account/trial")
async def trial_status(who=Depends(accounts.current), db=Depends(accounts.platform_db)):
    session = who[1]
    trial = (await db.execute(select(DBTrial).where(
        DBTrial.workspace_id == session.tenant_id, DBTrial.reset_at.is_(None)))).scalars().first()
    state = await plan_state.compute(db, session.tenant_id)
    return {"used": trial is not None, "ends_at": trial.ends_at.isoformat() if trial else None,
            "days_left": max(0, -(-(trial.ends_at - utcnow_naive()).total_seconds() // 86400)) if trial else None,
            "plan": state.plan if state else None, "access": state.access if state else None,
            "read_only": state.read_only if state else False}

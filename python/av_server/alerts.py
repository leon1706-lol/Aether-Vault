"""Alerts (failed run, metric change, budget, storage) and the weekly report, by email, Slack or Teams.

Mail goes through the outbox, chat messages through the webhook delivery ledger, so both are retried."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import func, select

from . import authz, edition, mailer, netguard, plan_state, usage
from .database import get_session, system_session_factory
from .models import (DBAccount, DBAlertRule, DBAuditLog, DBComment, DBCommit, DBRun, DBUser, DBWebhook,
                     DBWebhookDelivery, DEFAULT_TENANT_ID, utcnow_naive)
from .sso_crypto import decrypt_value, encrypt_value

router = APIRouter()
logger = logging.getLogger(__name__)
KINDS = ("failed_run", "metric_change", "budget", "storage", "weekly_report", "migration_approval",
         "migration_finished", "migration_failed", "sync_conflict")
CHANNELS = ("email", "slack", "teams")
#: kinds that repeat while their condition lasts, and how long a rule stays quiet after firing
QUIET = {"budget": timedelta(hours=1), "storage": timedelta(hours=24), "weekly_report": timedelta(days=6)}
HOOK_KINDS = ["alert"]  # marks the webhook rows that only carry alerts


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def _audit(db, who: str, action: str, tenant_id: str, details: dict | None = None, status_code: int = 200) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=status_code, tenant_id=tenant_id,
                      ts=utcnow_naive()))


async def _rules(db, tenant_id: str, project_id: str | None, kind: str) -> list[DBAlertRule]:
    rows = (await db.execute(select(DBAlertRule).where(
        DBAlertRule.tenant_id == tenant_id, DBAlertRule.kind == kind, DBAlertRule.enabled.is_(True)))).scalars()
    return [r for r in rows if r.project_id is None or r.project_id == project_id]


async def _deliver(rule_id: str, text: str, now: datetime, force: bool = False) -> bool:
    """Queues one message; uses its own session because the outbox is a platform table."""
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        rule = await db.get(DBAlertRule, rule_id, with_for_update=True)
        if rule is None:
            return False
        quiet = QUIET.get(rule.kind)
        if not force and quiet and rule.last_fired_at and rule.last_fired_at > now - quiet:
            return False
        target = decrypt_value(rule.target)
        if rule.channel == "email":
            mailer.queue(db, target, "alert", "en", text=text)
        else:
            db.add(DBWebhookDelivery(tenant_id=rule.tenant_id, webhook_id=target, event_id=None,
                                     event_kind="alert", project_id=rule.project_id, payload={"text": text},
                                     attempt=0, status="pending"))
        rule.last_fired_at = now
        await db.commit()
    return True


async def notify(db, tenant_id: str, project_id: str | None, kind: str, text: str) -> int:
    """Sends `text` to every rule of this kind that covers the project."""
    sent = 0
    for rule in await _rules(db, tenant_id, project_id, kind):
        try:
            sent += await _deliver(rule.id, text, utcnow_naive())
        except Exception:  # an alert must never break the change that caused it
            logger.exception("could not queue an alert")
    return sent


async def on_event(db, event) -> None:
    """Called for every event row; only a failed run matters here."""
    payload = event.payload or {}
    if event.kind == "run" and payload.get("action") == "failed":
        await notify(db, event.tenant_id, event.project_id, "failed_run",
                     f"Run {payload.get('run_id')} failed in project {event.project_id}.")


async def on_commit(db, tenant_id: str, project_id: str, commit_hash: str, metrics: dict, parent: str | None) -> None:
    rules = await _rules(db, tenant_id, project_id, "metric_change")
    if not rules or not parent:
        return
    before = (await db.execute(select(DBCommit.metrics).where(DBCommit.hash == parent))).scalar_one_or_none() or {}
    for rule in rules:
        config = rule.config or {}
        name = config.get("metric")
        old, new = before.get(name), (metrics or {}).get(name)
        if not isinstance(old, (int, float)) or not isinstance(new, (int, float)) or old == new:
            continue
        direction = config.get("direction", "any")
        if (direction == "up" and new < old) or (direction == "down" and new > old):
            continue
        change = abs(new - old) * 100 / abs(old) if old else float("inf")
        if change >= config.get("percent", 0):
            await _deliver(rule.id, f"{name} moved from {old} to {new} in commit {commit_hash[:7]} "
                                    f"(project {project_id}).", utcnow_naive())


# ---------------------------------------------------------------------------
# Scheduled checks (the job loop passes a bypass session)
# ---------------------------------------------------------------------------

async def check_storage(db, now: datetime) -> int:
    sent = 0
    rules = (await db.execute(select(DBAlertRule).where(
        DBAlertRule.kind == "storage", DBAlertRule.enabled.is_(True)))).scalars().all()
    for rule in rules:
        state = await plan_state.compute(db, rule.tenant_id, now=now)
        if state is None or not state.storage_limit:
            continue
        percent = await usage.used(db, rule.tenant_id) * 100 // state.storage_limit
        if percent >= (rule.config or {}).get("percent", 80):
            sent += await _deliver(rule.id, f"Storage is {percent}% full.", now)
    return sent


async def report_text(db, tenant_id: str, project_id: str | None, now: datetime) -> str:
    since = now - timedelta(days=7)

    async def count(model, when, *extra) -> int:
        where = [model.tenant_id == tenant_id, when >= since, *extra]
        if project_id:
            where.append(model.project_id == project_id)
        return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar() or 0

    lines = [f"Your week in Aether-Vault ({since.date()} to {now.date()})",
             f"Commits: {await count(DBCommit, DBCommit.timestamp)}",
             f"Runs started: {await count(DBRun, DBRun.created_at)}",
             f"Runs failed: {await count(DBRun, DBRun.created_at, DBRun.status == 'failed')}",
             f"Comments: {await count(DBComment, DBComment.created_at)}"]
    return "\n".join(lines)


async def weekly_report(db, now: datetime) -> int:
    sent = 0
    rules = (await db.execute(select(DBAlertRule).where(
        DBAlertRule.kind == "weekly_report", DBAlertRule.enabled.is_(True)))).scalars().all()
    for rule in rules:
        sent += await _deliver(rule.id, await report_text(db, rule.tenant_id, rule.project_id, now), now)
    return sent


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

def _caller(request: Request):
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    return principal, tenant_id, who


async def _allowed(db, request: Request, kind: str | None = None) -> None:
    principal, tenant_id, _ = _caller(request)
    if not authz.has_scope(getattr(request.state, "scopes", None), "policy:write"):
        raise HTTPException(status_code=403, detail="scope_denied: policy:write is required")
    await plan_state.require_feature(db, tenant_id, "weekly_report" if kind == "weekly_report" else "alerts",
                                     principal.platform_role if principal else None)


def _masked(rule: DBAlertRule) -> str:
    if rule.channel != "email":
        return f"{rule.channel} incoming webhook"
    name, _, domain = decrypt_value(rule.target).partition("@")
    return f"{name[:1]}***@{domain}"


def _out(rule: DBAlertRule) -> dict:
    return {"id": rule.id, "kind": rule.kind, "channel": rule.channel, "target": _masked(rule),
            "project_id": rule.project_id, "config": rule.config or {}, "enabled": rule.enabled,
            "last_fired_at": rule.last_fired_at.isoformat() if rule.last_fired_at else None}


def _config(kind: str, given) -> dict:
    given = given if isinstance(given, dict) else {}
    if kind == "metric_change":
        metric, percent, direction = given.get("metric"), given.get("percent", 0), given.get("direction", "any")
        if not isinstance(metric, str) or not metric or direction not in ("up", "down", "any") \
                or not isinstance(percent, (int, float)) or percent < 0:
            raise HTTPException(status_code=422, detail="metric_change needs metric, percent >= 0 and a direction")
        return {"metric": metric, "percent": percent, "direction": direction}
    if kind == "storage":
        percent = given.get("percent", 80)
        if not isinstance(percent, int) or not 1 <= percent <= 100:
            raise HTTPException(status_code=422, detail="storage percent is 1 to 100")
        return {"percent": percent}
    return {}


async def _check_email(db, tenant_id: str, address: str) -> None:
    """In the cloud only verified members can be mailed, so the server cannot be used to mail strangers."""
    if "@" not in address or len(address) > 254:
        raise HTTPException(status_code=422, detail="target must be an email address")
    if not edition.is_cloud():
        return
    async with system_session_factory() as system:
        system.info["bypass_rls"] = True
        found = (await system.execute(select(DBAccount.id).join(DBUser, DBUser.account_id == DBAccount.id).where(
            DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None), DBAccount.email == address.lower(),
            DBAccount.email_verified_at.is_not(None)).limit(1))).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=422, detail="target must be the verified email of a member")


@router.post("/api/alerts")
async def add_rule(request: Request, body: dict = Body(...), db=Depends(get_session)):
    kind, channel, target = body.get("kind"), body.get("channel"), body.get("target")
    if kind not in KINDS or channel not in CHANNELS or not isinstance(target, str) or not target:
        raise HTTPException(status_code=422, detail=f"kind is one of {', '.join(KINDS)}; channel one of "
                                                    f"{', '.join(CHANNELS)}; target is required")
    await _allowed(db, request, kind)
    _, tenant_id, who = _caller(request)
    config = _config(kind, body.get("config"))
    if channel == "email":
        await _check_email(db, tenant_id, target)
    else:
        if not target.startswith("https://"):
            raise HTTPException(status_code=422, detail="target must be an https webhook address")
        if edition.block_private_urls():
            try:
                netguard.check_url(target)
            except netguard.BlockedURL as exc:
                raise HTTPException(status_code=422, detail=str(exc))
        hook = DBWebhook(url=target, secret=encrypt_value(secrets.token_hex(32)), kinds=HOOK_KINDS,
                         project_id=body.get("project_id"))
        db.add(hook)
        await db.flush()
        target = hook.id
    rule = DBAlertRule(tenant_id=tenant_id, project_id=body.get("project_id"), kind=kind, config=config,
                       channel=channel, target=encrypt_value(target), created_by=who)
    db.add(rule)
    await db.flush()
    _audit(db, who, "alert.add", tenant_id, {"rule_id": rule.id, "kind": kind, "channel": channel}, status_code=201)
    await db.commit()
    return _out(rule)


async def _rule(db, tenant_id: str, rule_id: str) -> DBAlertRule:
    rule = await db.get(DBAlertRule, rule_id)
    if rule is None or rule.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Alert not found")
    return rule


@router.get("/api/alerts")
async def list_rules(request: Request, db=Depends(get_session)):
    await _allowed(db, request)
    _, tenant_id, _ = _caller(request)
    rows = (await db.execute(select(DBAlertRule).where(DBAlertRule.tenant_id == tenant_id)
                             .order_by(DBAlertRule.created_at))).scalars().all()
    return [_out(row) for row in rows]


@router.delete("/api/alerts/{rule_id}")
async def remove_rule(rule_id: str, request: Request, db=Depends(get_session)):
    await _allowed(db, request)
    _, tenant_id, who = _caller(request)
    rule = await _rule(db, tenant_id, rule_id)
    if rule.channel != "email":
        hook = await db.get(DBWebhook, decrypt_value(rule.target))
        if hook is not None:
            hook.active = False  # its delivery history stays
    await db.delete(rule)
    _audit(db, who, "alert.remove", tenant_id, {"rule_id": rule_id})
    await db.commit()
    return {"removed": rule_id}


@router.post("/api/alerts/{rule_id}/test")
async def test_rule(rule_id: str, request: Request, db=Depends(get_session)):
    await _allowed(db, request)
    _, tenant_id, who = _caller(request)
    rule = await _rule(db, tenant_id, rule_id)
    _audit(db, who, "alert.test", tenant_id, {"rule_id": rule_id})
    await db.commit()
    await _deliver(rule.id, "This is a test alert from Aether-Vault.", utcnow_naive(), force=True)
    return {"queued": rule.id}

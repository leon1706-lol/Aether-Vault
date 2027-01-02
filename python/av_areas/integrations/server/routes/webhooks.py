"""Part of the registry server: webhooks."""


import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from av_server.models import DBWebhook, DBWebhookDelivery, utcnow_naive
from fastapi import Depends, HTTPException, Query, Request
from typing import List, Optional
from av_server.sso_crypto import VALUE_PREFIX, encrypt_value
from av_server.audit import request_audit as _audit
from av_server.services.cursors import _decode_id_cursor, _encode_id_cursor, _parse_iso_dt
from av_server.services.events import _deliver_webhooks
from av_server.services.auth import _identity, require_scope
from av_server import alerts, edition, netguard
from sqlalchemy import delete, func, select
from av_server.database import get_session
from fastapi import APIRouter


router = APIRouter()


# --- webhook management ------------------------------------------------------

class WebhookCreate(BaseModel):
    url: str
    secret: str
    project_id: Optional[str] = None
    kinds: Optional[List[str]] = None


@router.post("/api/webhooks")
async def create_webhook(request: Request, wh: WebhookCreate,
                         db: AsyncSession = Depends(get_session)):
    if not wh.url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="url must be http(s)")
    if edition.block_private_urls():
        try:
            await asyncio.to_thread(netguard.check_url, wh.url)
        except netguard.BlockedURL as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    row = DBWebhook(url=wh.url, secret=encrypt_value(wh.secret), project_id=wh.project_id, kinds=wh.kinds)
    db.add(row)
    _audit(db, _identity(request), "webhook.create", wh.project_id, {"webhook_id": row.id, "url": wh.url}, status_code=201)
    await db.commit()
    return {"id": row.id, "url": wh.url, "active": True}


@router.get("/api/webhooks")
async def list_webhooks(limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                        db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(
        select(DBWebhook).order_by(DBWebhook.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {"webhooks": [
        {"id": w.id, "url": w.url, "project_id": w.project_id,
         "kinds": w.kinds, "active": w.active,
         "secret": ("***" if w.secret.startswith(VALUE_PREFIX) else w.secret[:3] + "…") if w.secret else None,
         # v1.2.5 per-webhook health — "is this currently healthy?" without joining
         # webhook_deliveries.
         "last_success_at": w.last_success_at.isoformat() if w.last_success_at else None,
         "last_failure_at": w.last_failure_at.isoformat() if w.last_failure_at else None,
         "consecutive_failures": w.consecutive_failures or 0,
         "disabled_reason": w.disabled_reason}
        for w in rows if w.kinds != alerts.HOOK_KINDS
    ]}


@router.post("/api/webhooks/{webhook_id}/enable")
async def enable_webhook(webhook_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Re-enables a webhook -- the explicit counterpart to auto-disable. Clears the
    failure streak so it starts from a clean slate."""
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    row.active = True
    row.disabled_reason = None
    row.consecutive_failures = 0
    _audit(db, _identity(request), "webhook.enable", row.project_id, {"webhook_id": webhook_id},
           status_code=200)
    await db.commit()
    return {"status": "enabled"}


@router.delete("/api/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str, request: Request,
                         db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    await db.execute(delete(DBWebhookDelivery).where(DBWebhookDelivery.webhook_id == webhook_id))
    await db.execute(delete(DBWebhook).where(DBWebhook.id == webhook_id))
    _audit(db, _identity(request), "webhook.delete", row.project_id, {"webhook_id": webhook_id}, status_code=200)
    await db.commit()
    return {"status": "deleted"}


@router.post("/api/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    await _deliver_webhooks(db, [row], {"id": -1, "kind": "webhook_test",
                                    "project_id": row.project_id, "payload": {"ping": True}})
    _audit(db, _identity(request), "webhook.test", row.project_id, {"webhook_id": webhook_id},
           status_code=200)
    await db.commit()
    return {"status": "delivered"}


# --- webhook delivery observability (v1.2.2) ----------------------------------

def _delivery_row_dict(d: "DBWebhookDelivery") -> dict:
    return {"id": d.id, "webhook_id": d.webhook_id, "event_id": d.event_id,
            "event_kind": d.event_kind, "project_id": d.project_id,
            "attempt": d.attempt, "status": d.status,
            "response_code": d.response_code, "last_error": d.last_error,
            "next_retry_at": d.next_retry_at.isoformat() if d.next_retry_at else None,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None}


@router.get("/api/admin/webhook-deliveries", dependencies=[Depends(require_scope("admin"))])
async def list_webhook_deliveries(
    status: Optional[str] = None,
    webhook_id: Optional[str] = None,
    event_kind: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Delivery-ledger observability: attempts, outcomes, retry schedule, dead-letters.
    Supports `event_kind`, `since`/`until` filters, and `cursor` pagination (same
    opaque-id scheme as /api/admin/audit)."""
    if cursor and offset:
        raise HTTPException(status_code=422, detail="Pass either `cursor` or `offset`, not both.")
    stmt = select(DBWebhookDelivery)
    count_stmt = select(func.count()).select_from(DBWebhookDelivery)
    for col, val in (
        (DBWebhookDelivery.status, status),
        (DBWebhookDelivery.webhook_id, webhook_id),
        (DBWebhookDelivery.event_kind, event_kind),
    ):
        if val:
            stmt = stmt.where(col == val)
            count_stmt = count_stmt.where(col == val)
    if since:
        cutoff = _parse_iso_dt(since, "since")
        stmt = stmt.where(DBWebhookDelivery.created_at >= cutoff)
        count_stmt = count_stmt.where(DBWebhookDelivery.created_at >= cutoff)
    if until:
        cutoff = _parse_iso_dt(until, "until")
        stmt = stmt.where(DBWebhookDelivery.created_at <= cutoff)
        count_stmt = count_stmt.where(DBWebhookDelivery.created_at <= cutoff)
    total = (await db.execute(count_stmt)).scalar_one()
    if cursor:
        stmt = stmt.where(DBWebhookDelivery.id < _decode_id_cursor(cursor))
        rows = (await db.execute(stmt.order_by(DBWebhookDelivery.id.desc()).limit(limit))).scalars().all()
    else:
        rows = (await db.execute(
            stmt.order_by(DBWebhookDelivery.id.desc()).limit(limit).offset(offset)
        )).scalars().all()
    next_cursor = _encode_id_cursor(rows[-1].id) if len(rows) == limit else None
    return {"deliveries": [_delivery_row_dict(d) for d in rows], "total": total,
            "limit": limit, "offset": offset, "next_cursor": next_cursor}


@router.post("/api/admin/webhook-deliveries/{delivery_id}/replay",
          dependencies=[Depends(require_scope("admin"))])
async def replay_webhook_delivery(delivery_id: int, request: Request,
                                  db: AsyncSession = Depends(get_session)):
    """Re-queues one failed/dead delivery for immediate retry -- the counterpart to
    waiting for the interval worker (which never touches a dead row again on its own).
    Resets the attempt counter to the full AV_WEBHOOK_MAX_ATTEMPTS budget."""
    row = (await db.execute(
        select(DBWebhookDelivery).where(DBWebhookDelivery.id == delivery_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Delivery not found")
    if row.status in ("delivered", "pending"):
        raise HTTPException(status_code=409,
                            detail=f"Delivery {delivery_id} is '{row.status}' — only "
                                   "'failed'/'dead' deliveries can be replayed.")
    row.status = "pending"
    row.attempt = 0
    row.last_error = None
    row.next_retry_at = utcnow_naive()
    _audit(db, _identity(request), "webhook.delivery_replay", row.project_id,
           {"delivery_id": delivery_id, "webhook_id": row.webhook_id}, status_code=200)
    await db.commit()
    return {"status": "queued", "delivery": _delivery_row_dict(row)}


@router.delete("/api/admin/webhook-deliveries", dependencies=[Depends(require_scope("admin"))])
async def purge_webhook_deliveries(request: Request, status: str = Query(..., pattern="^(failed|dead)$"),
                                   webhook_id: str | None = None, db: AsyncSession = Depends(get_session)):
    """Deletes failed or dead ledger rows (never pending or delivered ones), optionally for one webhook."""
    stmt = delete(DBWebhookDelivery).where(DBWebhookDelivery.status == status)
    if webhook_id:
        stmt = stmt.where(DBWebhookDelivery.webhook_id == webhook_id)
    result = await db.execute(stmt)
    _audit(db, _identity(request), "webhook.delivery_purge", None,
           {"status": status, "webhook_id": webhook_id, "deleted": result.rowcount}, status_code=200)
    await db.commit()
    return {"deleted": result.rowcount, "status": status}

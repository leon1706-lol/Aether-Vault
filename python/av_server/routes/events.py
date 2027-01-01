"""Part of the registry server: events."""


import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import DBEvent, utcnow_naive
from fastapi import Depends, Query, Request
from ..services.events import EVENT_RETENTION_DAYS
from typing import Optional
from ..audit import request_audit as _audit
from ..services.auth import _identity
from sqlalchemy import delete, func, select
from ..database import get_session
from .. import holds
from datetime import timedelta
from fastapi import APIRouter


router = APIRouter()


@router.get("/api/events")
async def list_events(
    since: int = 0,
    project_id: Optional[str] = None,
    kinds: Optional[str] = None,
    run_id: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    wait: int = Query(0, ge=0, le=60),
    db: AsyncSession = Depends(get_session),
):
    """Resumable ordered event feed. wait=<secs> long-polls for at least one new row.
    `run_id` matches events whose payload carries that run id. Response also carries
    `gap`: true when `since` predates this project's oldest retained event id, so a
    resuming consumer can tell "I missed events" apart from "there are simply no new ones"."""
    kind_list = [k.strip() for k in kinds.split(",")] if kinds else None
    waited = 0.0

    async def _fetch():
        stmt = select(DBEvent).where(DBEvent.id > since)
        if project_id:
            stmt = stmt.where((DBEvent.project_id == project_id) | (DBEvent.project_id.is_(None)))
        if kind_list:
            stmt = stmt.where(DBEvent.kind.in_(kind_list))
        if run_id:
            stmt = stmt.where(DBEvent.payload["run_id"].as_string() == run_id)
        rows = (await db.execute(stmt.order_by(DBEvent.id.asc()).limit(limit))).scalars().all()
        return [
            {"id": e.id, "ts": e.ts.isoformat() if e.ts else None,
             "kind": e.kind, "project_id": e.project_id, "payload": e.payload}
            for e in rows
        ]

    events = await _fetch()
    while not events and wait > waited:
        await asyncio.sleep(0.5)
        waited += 0.5
        events = await _fetch()

    next_cursor = events[-1]["id"] if events else since

    gap = False
    if since > 0:
        oldest_stmt = select(func.min(DBEvent.id))
        if project_id:
            oldest_stmt = oldest_stmt.where(
                (DBEvent.project_id == project_id) | (DBEvent.project_id.is_(None)))
        oldest_id = (await db.execute(oldest_stmt)).scalar_one_or_none()
        gap = oldest_id is not None and since < oldest_id - 1
        return {"events": events, "next_cursor": next_cursor, "gap": gap,
                "oldest_id": oldest_id}
    return {"events": events, "next_cursor": next_cursor, "gap": False, "oldest_id": None}


QUERY_BEFORE_DAYS_DEFAULT = EVENT_RETENTION_DAYS


@router.delete("/api/events")
async def prune_events(request: Request, before_days: int = QUERY_BEFORE_DAYS_DEFAULT,
                       db: AsyncSession = Depends(get_session)):
    """Manual retention pruning (default also applied automatically during GC)."""

    cutoff = utcnow_naive() - timedelta(days=max(before_days, 0))
    pairs = await holds.held_pairs(db)
    result = await db.execute(delete(DBEvent).where(DBEvent.ts < cutoff, *holds.removable_events(pairs)))
    await db.commit()
    _audit(db, _identity(request), "events.prune", None, {"deleted": result.rowcount, "before_days": before_days}, status_code=200)
    await db.commit()
    return {"deleted": result.rowcount, "held_projects": len(pairs)}

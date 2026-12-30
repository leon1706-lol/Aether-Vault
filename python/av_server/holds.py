"""Legal hold: nothing may remove the data of a held project. Every path that deletes asks here.

Commits, refs, runs and events of a held project stay, and so do its files, because garbage collection keeps what
any commit refers to. Audit records name no project reliably, so none of a held workspace's records are removed."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_, select, tuple_

from . import authz, holds_rules
from .database import get_session
from .models import DBAuditLog, DBCommit, DBEvent, DBLegalHold, DBProject, DEFAULT_TENANT_ID, utcnow_naive

router = APIRouter()
SCOPE = "hold:manage"
MAX_REASON = 2000


async def held_projects(db, tenant_id: str) -> set[str]:
    return set((await db.execute(select(DBLegalHold.project_id).where(
        DBLegalHold.tenant_id == tenant_id, DBLegalHold.released_at.is_(None)))).scalars())


async def held_pairs(db) -> set[tuple[str, str]]:
    """Every (workspace, project) under hold; for jobs that run across workspaces."""
    rows = await db.execute(select(DBLegalHold.tenant_id, DBLegalHold.project_id).where(
        DBLegalHold.released_at.is_(None)))
    return {(tenant, project) for tenant, project in rows.all()}


async def tenant_is_held(db, tenant_id: str) -> bool:
    return not holds_rules.may_remove(await held_projects(db, tenant_id), None)


def removable_events(pairs: set[tuple[str, str]]) -> tuple:
    """Conditions for a bulk delete of events that leaves held projects alone."""
    if not pairs:
        return ()
    return (or_(DBEvent.project_id.is_(None), tuple_(DBEvent.tenant_id, DBEvent.project_id).not_in(list(pairs))),)


def removable_audit(pairs: set[tuple[str, str]]) -> tuple:
    if not pairs:
        return ()
    return (DBAuditLog.tenant_id.not_in(sorted({tenant for tenant, _ in pairs})),)


def _hold_audit(db, who: str, action: str, tenant_id: str, project_id: str | None, details: dict, status: int) -> None:
    db.add(DBAuditLog(username=who, action=action, project_id=project_id, details=details, status_code=status,
                      tenant_id=tenant_id, ts=utcnow_naive()))


async def refuse_if_held(db, tenant_id: str, project_id: str | None, action: str, who: str) -> None:
    """Call before anything is changed: the refusal is recorded and committed, then raised."""
    if holds_rules.may_remove(await held_projects(db, tenant_id), project_id):
        return
    _hold_audit(db, who, "hold.refused", tenant_id, project_id, {"action": action}, 403)
    await db.commit()
    raise HTTPException(status_code=403, detail={"error": "policy_denied", "reason": "legal hold"})


def _caller(request: Request) -> tuple[str, str]:
    principal = getattr(request.state, "principal", None)
    return (principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID,
            principal.username if principal and principal.username else "anonymous")


def _require(request: Request) -> None:
    if not authz.has_scope(getattr(request.state, "scopes", None), SCOPE):
        raise HTTPException(status_code=403, detail=f"scope_denied: {SCOPE} is required")


def _out(row: DBLegalHold) -> dict:
    return {"id": row.id, "project_id": row.project_id, "reason": row.reason, "set_by": row.set_by,
            "set_at": row.created_at.isoformat(), "released_by": row.released_by,
            "released_at": row.released_at.isoformat() if row.released_at else None,
            "release_reason": row.release_reason}


async def _reason(request: Request) -> str:
    try:
        body = await request.json()
    except ValueError:
        body = None
    reason = body.get("reason") if isinstance(body, dict) else None
    if not isinstance(reason, str) or not reason.strip() or len(reason) > MAX_REASON:
        raise HTTPException(status_code=422, detail=f"a reason of 1 to {MAX_REASON} characters is required")
    return reason.strip()


async def _known(db, tenant_id: str, project_id: str) -> bool:
    for model, column in ((DBCommit, DBCommit.project_id), (DBProject, DBProject.id)):
        found = await db.execute(select(column).where(column == project_id, model.tenant_id == tenant_id).limit(1))
        if found.first() is not None:
            return True
    return False


async def _active(db, tenant_id: str, project_id: str) -> DBLegalHold | None:
    return (await db.execute(select(DBLegalHold).where(
        DBLegalHold.tenant_id == tenant_id, DBLegalHold.project_id == project_id,
        DBLegalHold.released_at.is_(None)).with_for_update())).scalar_one_or_none()


@router.get("/api/holds")
async def list_holds(request: Request, released: bool = False, db=Depends(get_session)):
    tenant_id, _ = _caller(request)
    stmt = select(DBLegalHold).where(DBLegalHold.tenant_id == tenant_id).order_by(DBLegalHold.id)
    if not released:
        stmt = stmt.where(DBLegalHold.released_at.is_(None))
    return [_out(row) for row in (await db.execute(stmt)).scalars()]


@router.get("/api/holds/{project_id}")
async def show_hold(project_id: str, request: Request, db=Depends(get_session)):
    tenant_id, _ = _caller(request)
    rows = (await db.execute(select(DBLegalHold).where(
        DBLegalHold.tenant_id == tenant_id, DBLegalHold.project_id == project_id)
        .order_by(DBLegalHold.id))).scalars().all()
    return {"project_id": project_id, "held": any(row.released_at is None for row in rows),
            "history": [_out(row) for row in rows]}


@router.post("/api/holds/{project_id}", status_code=201)
async def set_hold(project_id: str, request: Request, db=Depends(get_session)):
    _require(request)
    tenant_id, who = _caller(request)
    reason = await _reason(request)
    if not await _known(db, tenant_id, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    if await _active(db, tenant_id, project_id) is not None:
        raise HTTPException(status_code=409, detail="the project is already held")
    row = DBLegalHold(tenant_id=tenant_id, project_id=project_id, reason=reason, set_by=who, created_at=utcnow_naive())
    db.add(row)
    await db.flush()
    _hold_audit(db, who, "hold.set", tenant_id, project_id, {"reason": reason}, 201)
    await db.commit()
    return _out(row)


@router.post("/api/holds/{project_id}/release")
async def release_hold(project_id: str, request: Request, db=Depends(get_session)):
    _require(request)
    tenant_id, who = _caller(request)
    reason = await _reason(request)
    row = await _active(db, tenant_id, project_id)
    if row is None:
        raise HTTPException(status_code=404, detail="the project is not held")
    two_person = os.environ.get("AV_MIGRATION_FOUR_EYES") == "1"
    if not holds_rules.may_release(True, row.set_by, who, two_person):
        _hold_audit(db, who, "hold.refused", tenant_id, project_id, {"action": "hold.release"}, 403)
        await db.commit()
        raise HTTPException(status_code=403, detail={"error": "policy_denied",
                                                     "reason": "a second person must release the hold"})
    row.released_at, row.released_by, row.release_reason = utcnow_naive(), who, reason
    _hold_audit(db, who, "hold.released", tenant_id, project_id, {"reason": reason}, 200)
    await db.commit()
    return _out(row)

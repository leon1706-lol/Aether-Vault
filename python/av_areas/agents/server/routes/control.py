"""What steers agents from outside: the project freeze, curriculum tasks, experiment plans and tool manifests."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from av_server.audit import request_audit as _audit
from av_server.database import get_session
from av_server.models import DBPlan, DBProjectFreeze, DBTask, DBToolManifest, _new_uuid, utcnow_naive
from av_server.services.auth import _identity, require_scope
from av_server.services.events import _emit_event
from av_server.services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id

router = APIRouter()


# --- Project freeze (kill-switch) ---------------------------------------------

def _freeze_to_dict(project_id: str, row: Optional[DBProjectFreeze]) -> dict:
    if row is None:
        return {"project_id": project_id, "frozen": False, "reason": None,
                "frozen_by": None, "frozen_at": None}
    return {"project_id": row.project_id, "frozen": row.frozen, "reason": row.reason,
            "frozen_by": row.frozen_by,
            "frozen_at": row.frozen_at.isoformat() if row.frozen_at else None}


@router.get("/api/freeze/{project_id}")
async def get_freeze_state(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == project_id)
    )).scalar_one_or_none()
    return _freeze_to_dict(project_id, row)


@router.post("/api/freeze/{project_id}", dependencies=[Depends(require_scope("admin"))])
async def set_freeze_state(project_id: str, request: Request, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_session)):
    """Global per-project kill-switch: while frozen, both the client and this scope-gated
    route refuse every write except reads and rollback -- a rogue local client can't
    just skip the client-side check. Requires the `admin` scope."""
    frozen = bool(body.get("frozen"))
    row = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == project_id)
    )).scalar_one_or_none()
    now = utcnow_naive()
    if row is None:
        row = DBProjectFreeze(project_id=project_id, frozen=frozen, reason=body.get("reason"),
                              frozen_by=_identity(request) if frozen else None,
                              frozen_at=now if frozen else None, updated_at=now)
        db.add(row)
    else:
        row.frozen = frozen
        row.reason = body.get("reason") if frozen else None
        row.frozen_by = _identity(request) if frozen else None
        row.frozen_at = now if frozen else None
        row.updated_at = now
    await _emit_event(db, project_id, "freeze",
                      {"action": "frozen" if frozen else "unfrozen", "reason": row.reason})
    _audit(db, _identity(request), "freeze.set", project_id,
          {"frozen": frozen, "reason": row.reason}, status_code=200)
    await db.commit()
    return _freeze_to_dict(project_id, row)


# --- Curriculum tasks (todo.md B.8) -------------------------------------------

@router.post("/api/tasks")
async def create_task(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    task_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    title = body.get("title")
    if not project_id or not title:
        raise HTTPException(status_code=422, detail="project_id and title are required")
    exists = (await db.execute(select(DBTask).where(DBTask.id == task_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    now = utcnow_naive()
    row = DBTask(id=task_id, project_id=project_id, title=title,
                description=body.get("description"), difficulty=body.get("difficulty"),
                status="proposed", created_by=_identity(request), created_at=now, updated_at=now)
    db.add(row)
    _audit(db, _identity(request), "task.propose", project_id, {"task_id": task_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": task_id}


def _task_to_dict(r: DBTask) -> dict:
    return {"id": r.id, "project_id": r.project_id, "title": r.title,
            "description": r.description, "difficulty": r.difficulty, "status": r.status,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/tasks")
async def list_tasks(project_id: Optional[str] = None, status: Optional[str] = None,
                     limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    stmt = select(DBTask).order_by(DBTask.created_at.desc())
    if project_id:
        stmt = stmt.where(DBTask.project_id == project_id)
    if status:
        stmt = stmt.where(DBTask.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"tasks": [_task_to_dict(r) for r in rows]}


@router.post("/api/tasks/{task_id}/status")
async def update_task_status(task_id: str, request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    new_status = body.get("status")
    if new_status not in ("accepted", "rejected"):
        raise HTTPException(status_code=422, detail="status must be 'accepted' or 'rejected'")
    row = (await db.execute(select(DBTask).where(DBTask.id == task_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Task not found")
    row.status = new_status
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), f"task.{new_status}", row.project_id, {"task_id": task_id},
          status_code=200)
    await db.commit()
    return _task_to_dict(row)


# ---------------------------------------------------------------------------
# RSI R3 (v1.3.1): experiment plans. Budget accounts are the evaluation area's.
# ---------------------------------------------------------------------------

@router.post("/api/plans")
async def create_plan(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    plan_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    row = DBPlan(id=plan_id, project_id=project_id, object_id=object_id,
                created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "plan.create", project_id, {"plan_id": plan_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": plan_id}


def _plan_to_dict(r: DBPlan) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/plans")
async def list_plans(project_id: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    stmt = select(DBPlan).order_by(DBPlan.created_at.desc())
    if project_id:
        stmt = stmt.where(DBPlan.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"plans": [_plan_to_dict(r) for r in rows]}


@router.get("/api/plans/{plan_id}")
async def get_plan(plan_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Plan not found")
    return _plan_to_dict(row)


# --- Tool permission manifests -------------------------------------------------

@router.post("/api/tool-manifests", dependencies=[Depends(require_scope("improver:write"))])
async def create_tool_manifest(request: Request, body: Dict[str, Any] = Body(...),
                               db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    improver_id = body.get("improver_id")
    if not project_id or not improver_id:
        raise HTTPException(status_code=422, detail="project_id and improver_id are required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    manifest_id = body.get("id") or _new_uuid()
    row = DBToolManifest(id=manifest_id, project_id=project_id, improver_id=improver_id,
                         object_id=object_id, created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "tools.manifest_set", project_id,
          {"manifest_id": manifest_id, "improver_id": improver_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": manifest_id}


def _tool_manifest_to_dict(r: DBToolManifest) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "object_id": r.object_id, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/tool-manifests/latest")
async def get_latest_tool_manifest(project_id: str, improver_id: str,
                                   db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBToolManifest)
        .where(DBToolManifest.project_id == project_id, DBToolManifest.improver_id == improver_id)
        .order_by(DBToolManifest.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No tool manifest published for this improver version")
    return _tool_manifest_to_dict(row)


@router.get("/api/tool-manifests/{manifest_id}")
async def get_tool_manifest(manifest_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBToolManifest).where(DBToolManifest.id == manifest_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Tool manifest not found")
    return _tool_manifest_to_dict(row)

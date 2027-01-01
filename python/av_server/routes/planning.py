"""Part of the registry server: planning."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBPlan, DBRun, DBTask, _new_uuid, utcnow_naive
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id
from ..services.events import _emit_event
from ..services.auth import _identity
from av_areas.runs.server.service import _run_to_dict
from ..database import get_session
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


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
# RSI R3 (v1.3.1): experiment plans and scheduler hooks. Budget accounts are the evaluation area's.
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


# --- Scheduler hooks (todo.md D.20) --------------------------------------------

@router.post("/api/runs/{run_id}/stop")
async def stop_run(run_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                   db: AsyncSession = Depends(get_session)):
    """External stop (a scheduler, an auto-stop check) -- distinct from `/complete`/
    `/fail`: `status` becomes `"stopped"`, not `"failed"`, so a dashboard can tell
    "training genuinely failed" apart from "something outside decided to end it"."""
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    reason = (body or {}).get("reason")
    r.status = "stopped"
    r.stop_reason = reason
    r.completed_at = utcnow_naive()
    r.updated_at = r.completed_at
    await _emit_event(db, r.project_id, "run", {"action": "stopped", "run_id": run_id, "reason": reason})
    _audit(db, _identity(request), "run.stopped", r.project_id, {"run_id": run_id, "reason": reason},
          status_code=200)
    await db.commit()
    return {"status": "stopped", "id": run_id, "stop_reason": reason}


@router.get("/api/scheduler/queue")
async def scheduler_queue(project_id: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
                          db: AsyncSession = Depends(get_session)):
    """The live set of running runs a scheduler can act on -- same fields as
    `GET /api/runs` but purpose-named for "what's currently in flight"."""
    stmt = select(DBRun).where(DBRun.status == "running").order_by(DBRun.created_at.asc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"queue": [_run_to_dict(r) for r in rows]}

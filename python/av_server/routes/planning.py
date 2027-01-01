"""Part of the registry server: planning."""


from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBBudget, DBPlan, DBRun, DBTask, _new_uuid, utcnow_naive
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id
from ..services.events import _emit_event
from ..services.auth import _identity
from av_areas.runs.server.service import _run_to_dict
from .. import alerts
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
# RSI R3 (v1.3.1): experiment plans, budget accounts, scheduler hooks.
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


# --- Budget accounts -----------------------------------------------------------

@router.post("/api/budgets")
async def create_budget(request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    budget_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    scope = body.get("scope")
    scope_ref = body.get("scope_ref")
    if not project_id or scope not in ("run", "lineage") or not scope_ref:
        raise HTTPException(status_code=422,
                            detail="project_id, scope ('run'|'lineage'), and scope_ref are required")
    exists = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    row = DBBudget(
        id=budget_id, project_id=project_id, scope=scope, scope_ref=scope_ref,
        compute_seconds_limit=body.get("compute_seconds_limit"),
        storage_bytes_limit=body.get("storage_bytes_limit"),
        step_limit=body.get("step_limit"),
        created_by=_identity(request), created_at=utcnow_naive(), updated_at=utcnow_naive(),
    )
    db.add(row)
    _audit(db, _identity(request), "budget.set", project_id, {"budget_id": budget_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": budget_id}


def _budget_to_dict(r: DBBudget) -> dict:
    return {"id": r.id, "project_id": r.project_id, "scope": r.scope, "scope_ref": r.scope_ref,
            "compute_seconds_limit": r.compute_seconds_limit,
            "storage_bytes_limit": r.storage_bytes_limit, "step_limit": r.step_limit,
            "compute_seconds_used": r.compute_seconds_used,
            "storage_bytes_used": r.storage_bytes_used, "steps_used": r.steps_used,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


@router.get("/api/budgets/{budget_id}")
async def get_budget(budget_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Budget not found")
    return _budget_to_dict(row)


@router.get("/api/budgets")
async def list_budgets(project_id: Optional[str] = None, scope_ref: Optional[str] = None,
                       limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                       db: AsyncSession = Depends(get_session)):
    stmt = select(DBBudget).order_by(DBBudget.created_at.desc())
    if project_id:
        stmt = stmt.where(DBBudget.project_id == project_id)
    if scope_ref:
        stmt = stmt.where(DBBudget.scope_ref == scope_ref)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"budgets": [_budget_to_dict(r) for r in rows]}


def _budget_exceeded_dims(row: DBBudget) -> List[str]:
    from ..budget_rules import exceeded_dims

    return exceeded_dims(row.compute_seconds_used, row.compute_seconds_limit, row.storage_bytes_used,
                         row.storage_bytes_limit, row.steps_used, row.step_limit)


async def _auto_stop_runs(db: AsyncSession, row: DBBudget, dims: List[str]) -> List[str]:
    """Stops the running runs a budget covers: the one run (`scope == "run"`) or the run and all its descendants
    (`"lineage"`). Returns the ids stopped; same status/event as `POST /api/runs/{id}/stop`."""
    wanted, frontier = {row.scope_ref}, [row.scope_ref]
    if row.scope == "lineage":
        while frontier and len(wanted) < 5000:
            kids = (await db.execute(
                select(DBRun.id).where(DBRun.parent_run_id.in_(frontier), DBRun.project_id == row.project_id)
            )).scalars().all()
            frontier = [k for k in kids if k not in wanted]
            wanted.update(frontier)
    running = (await db.execute(
        select(DBRun).where(DBRun.id.in_(wanted), DBRun.project_id == row.project_id, DBRun.status == "running")
    )).scalars().all()
    reason = f"budget_exhausted: {', '.join(dims)}"
    for run in running:
        run.status, run.stop_reason = "stopped", reason
        run.completed_at = run.updated_at = utcnow_naive()
        await _emit_event(db, run.project_id, "run", {"action": "stopped", "run_id": run.id, "reason": reason})
    return [run.id for run in running]


@router.post("/api/budgets/{budget_id}/consume")
async def consume_budget(budget_id: str, request: Request, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_session)):
    """Increments usage counters (never decrements) and reports whether any limit is now
    exceeded, so the caller can react in the SAME round trip that recorded the spend,
    rather than a separate read-after-write that could race another consumer. With `auto_stop: true` an exhausted
    budget also stops the runs it covers, so a scheduler needs no second call."""
    row = (await db.execute(
        select(DBBudget).where(DBBudget.id == budget_id).with_for_update()
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Budget not found")
    row.compute_seconds_used += float(body.get("compute_seconds", 0) or 0)
    row.storage_bytes_used += int(body.get("storage_bytes", 0) or 0)
    row.steps_used += int(body.get("steps", 0) or 0)
    row.updated_at = utcnow_naive()
    exceeded = _budget_exceeded_dims(row)
    stopped = await _auto_stop_runs(db, row, exceeded) if exceeded and body.get("auto_stop") else []
    if exceeded:
        await alerts.notify(db, row.tenant_id, row.project_id, "budget",
                            f"Budget of project {row.project_id} is used up: {', '.join(exceeded)}.")
    _audit(db, _identity(request), "budget.consume", row.project_id,
          {"budget_id": budget_id, "exceeded": exceeded, "stopped_runs": stopped}, status_code=200)
    await db.commit()
    return {**_budget_to_dict(row), "exhausted": bool(exceeded), "exceeded_dims": exceeded, "stopped_runs": stopped}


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

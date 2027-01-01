"""The registry's side of the sandbox: the index of submitted jobs, published action logs and the scheduler's
queue. The registry runs nothing itself."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from av_areas.runs.server.service import _run_to_dict
from av_server.audit import request_audit as _audit
from av_server.database import get_session
from av_server.models import DBRun, _new_uuid, utcnow_naive
from av_server.services.auth import _identity, require_scope
from av_server.services.events import _emit_event
from av_server.services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id

from .tables import DBActionLog, DBSandboxJob

router = APIRouter()


# ---------------------------------------------------------------------------
# RSI R5 (v1.3.1): sandbox jobs, tool manifests, action logs.
# ---------------------------------------------------------------------------

@router.post("/api/sandbox/jobs", dependencies=[Depends(require_scope("improver:write"))])
async def create_sandbox_job(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Records a job submission -- the driver itself already started (or ran) the real
    job by the time this is called; this is the index/audit row, not the execution."""
    job_id = body.get("id")
    project_id = body.get("project_id")
    driver = body.get("driver")
    if not job_id or not project_id or driver not in ("local", "docker", "kubernetes", "slurm"):
        raise HTTPException(status_code=422,
                            detail="id, project_id, and a valid driver are required")
    exists = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": job_id}
    now = utcnow_naive()
    row = DBSandboxJob(id=job_id, project_id=project_id, improver_id=body.get("improver_id"),
                       driver=driver, state=body.get("state", "pending"),
                       command=body.get("command"), created_by=_identity(request),
                       created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "sandbox",
                      {"action": "submitted", "job_id": job_id, "driver": driver})
    _audit(db, _identity(request), "sandbox.submit", project_id, {"job_id": job_id, "driver": driver},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": job_id}


def _sandbox_job_to_dict(r: DBSandboxJob) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "driver": r.driver, "state": r.state, "exit_code": r.exit_code,
            "command": r.command, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.post("/api/sandbox/jobs/{job_id}/status", dependencies=[Depends(require_scope("improver:write"))])
async def update_sandbox_job_status(job_id: str, request: Request, body: Dict[str, Any] = Body(...),
                                    db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    new_state = body.get("state")
    if new_state not in ("pending", "running", "succeeded", "failed", "cancelled"):
        raise HTTPException(status_code=422, detail="invalid state")
    row.state = new_state
    row.exit_code = body.get("exit_code")
    row.updated_at = utcnow_naive()
    if new_state in ("succeeded", "failed", "cancelled"):
        await _emit_event(db, row.project_id, "sandbox",
                          {"action": new_state, "job_id": job_id})
    _audit(db, _identity(request), "sandbox.status", row.project_id,
          {"job_id": job_id, "state": new_state}, status_code=200)
    await db.commit()
    return _sandbox_job_to_dict(row)


@router.get("/api/sandbox/jobs/{job_id}")
async def get_sandbox_job(job_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    return _sandbox_job_to_dict(row)


@router.get("/api/sandbox/jobs")
async def list_sandbox_jobs(project_id: Optional[str] = None, state: Optional[str] = None,
                            limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_session)):
    stmt = select(DBSandboxJob).order_by(DBSandboxJob.created_at.desc())
    if project_id:
        stmt = stmt.where(DBSandboxJob.project_id == project_id)
    if state:
        stmt = stmt.where(DBSandboxJob.state == state)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"jobs": [_sandbox_job_to_dict(r) for r in rows]}


@router.post("/api/sandbox/jobs/{job_id}/cancel", dependencies=[Depends(require_scope("improver:write"))])
async def cancel_sandbox_job_record(job_id: str, request: Request,
                                    db: AsyncSession = Depends(get_session)):
    """Records that a cancellation was requested/performed -- the actual cancel() call
    happens client-side before this is called; same split as job creation above."""
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    row.state = "cancelled"
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "sandbox", {"action": "cancelled", "job_id": job_id})
    _audit(db, _identity(request), "sandbox.cancel", row.project_id, {"job_id": job_id}, status_code=200)
    await db.commit()
    return _sandbox_job_to_dict(row)


# --- Action logs (deterministic replay, todo.md G.31) --------------------------

@router.post("/api/action-logs")
async def create_action_log(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    log_id = body.get("id") or _new_uuid()
    row = DBActionLog(id=log_id, project_id=project_id, run_id=body.get("run_id"),
                      object_id=object_id, created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "action_log.publish", project_id,
          {"action_log_id": log_id, "run_id": row.run_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": log_id}


def _action_log_to_dict(r: DBActionLog) -> dict:
    return {"id": r.id, "project_id": r.project_id, "run_id": r.run_id,
            "object_id": r.object_id, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/action-logs/{log_id}")
async def get_action_log(log_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBActionLog).where(DBActionLog.id == log_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Action log not found")
    return _action_log_to_dict(row)


@router.get("/api/action-logs")
async def list_action_logs(project_id: Optional[str] = None, run_id: Optional[str] = None,
                           limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBActionLog).order_by(DBActionLog.created_at.desc())
    if project_id:
        stmt = stmt.where(DBActionLog.project_id == project_id)
    if run_id:
        stmt = stmt.where(DBActionLog.run_id == run_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"action_logs": [_action_log_to_dict(r) for r in rows]}


# --- Scheduler hooks (todo.md D.20) --------------------------------------------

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

"""Part of the registry server: sandbox."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBActionLog, DBRun, DBSandboxJob, DBToolManifest, _new_uuid, utcnow_naive
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id
from ..services.events import _emit_event
from av_areas.runs.server.service import _fetch_run
from ..services.auth import _identity, require_scope
from ..database import get_session
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


# --- Cross-run search (todo.md E.24) ------------------------------------------------

@router.get("/api/search/runs")
async def search_runs(project_id: Optional[str] = None, metric: str = "",
                      direction: str = "up", min_delta: float = 0.0, limit: int = Query(50, ge=1, le=500),
                      db: AsyncSession = Depends(get_session)):
    """A structured predicate: runs whose `metric` moved `direction` by at least
    `min_delta` relative to their PARENT run's latest value for that metric.
    Deterministic, no LLM, no external index -- a bounded scan plus one parent lookup each."""
    if not metric:
        raise HTTPException(status_code=422, detail="metric is required")
    if direction not in ("up", "down"):
        raise HTTPException(status_code=422, detail="direction must be 'up' or 'down'")
    stmt = select(DBRun).order_by(DBRun.created_at.desc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    rows = (await db.execute(stmt.limit(500))).scalars().all()  # bounded scan window

    matches = []
    for r in rows:
        val = (r.metrics_summary or {}).get(metric)
        if not isinstance(val, (int, float)) or not r.parent_run_id:
            continue
        parent = await _fetch_run(db, r.parent_run_id)
        if not parent:
            continue
        parent_val = (parent.metrics_summary or {}).get(metric)
        if not isinstance(parent_val, (int, float)):
            continue
        delta = val - parent_val
        if (direction == "up" and delta >= min_delta) or (direction == "down" and -delta >= min_delta):
            matches.append({"run_id": r.id, "parent_run_id": r.parent_run_id, "metric": metric,
                            "value": val, "parent_value": parent_val, "delta": delta})
        if len(matches) >= limit:
            break
    return {"matches": matches}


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

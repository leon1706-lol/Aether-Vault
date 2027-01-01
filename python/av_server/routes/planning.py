"""External stop of a run and the scheduler's queue."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBRun, utcnow_naive
from ..audit import request_audit as _audit
from ..services.events import _emit_event
from ..services.auth import _identity
from av_areas.runs.server.service import _run_to_dict
from ..database import get_session
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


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

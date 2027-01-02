"""The routes of the research area: causal links between a change and a result, and the search across runs."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from av_areas.runs.server.service import _fetch_run
from av_server.audit import request_audit as _audit
from av_server.database import get_session
from av_server.models import DBCausalLink, DBRun, utcnow_naive
from av_server.services.auth import _identity

router = APIRouter()


@router.post("/api/causal-links")
async def create_causal_link(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    cause_type = body.get("cause_type")
    cause_ref = body.get("cause_ref")
    effect_metric = body.get("effect_metric")
    if not project_id or cause_type not in ("change_set", "commit") or not cause_ref or not effect_metric:
        raise HTTPException(status_code=422,
                            detail="project_id, cause_type ('change_set'|'commit'), "
                                   "cause_ref, and effect_metric are required")
    row = DBCausalLink(project_id=project_id, cause_type=cause_type, cause_ref=cause_ref,
                       effect_metric=effect_metric, effect_delta=body.get("effect_delta"),
                       verified=bool(body.get("verified")), created_by=_identity(request),
                       created_at=utcnow_naive())
    db.add(row)
    await db.flush()
    _audit(db, _identity(request), "causal_link.create", project_id, {"causal_link_id": row.id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id}


@router.get("/api/causal-links")
async def list_causal_links(project_id: Optional[str] = None, cause_ref: Optional[str] = None,
                            limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBCausalLink).order_by(DBCausalLink.created_at.desc())
    if project_id:
        stmt = stmt.where(DBCausalLink.project_id == project_id)
    if cause_ref:
        stmt = stmt.where(DBCausalLink.cause_ref == cause_ref)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"causal_links": [
        {"id": r.id, "project_id": r.project_id, "cause_type": r.cause_type,
         "cause_ref": r.cause_ref, "effect_metric": r.effect_metric,
         "effect_delta": r.effect_delta, "verified": r.verified, "created_by": r.created_by,
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in rows]}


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

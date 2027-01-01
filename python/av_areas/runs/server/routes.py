"""Part of the registry server: runs."""


import base64
import re
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from av_server.models import DBBudget, DBCommit, DBObject, DBPlan, DBRun, DBRunCommit, _new_uuid, utcnow_naive
from av_server.audit import request_audit as _audit
from av_server.services.store import _cas_tenant_id
from av_server.services.events import _emit_event
from av_areas.runs.server.service import _fetch_run, _run_to_dict, _summarize_tree_diff
from av_server.services.auth import _identity
from sqlalchemy import and_, func, or_, select
from datetime import datetime
from av_server.database import get_session
from av_server.services.trees import resolve_tree
from fastapi import APIRouter


router = APIRouter()


@router.post("/api/runs")
async def create_run(request: Request, run: Dict[str, Any] = Body(...),
                     db: AsyncSession = Depends(get_session)):
    run_id = run.get("id") or _new_uuid()
    project_id = run.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    exists = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}  # idempotent create (multi-agent safe)
    now = utcnow_naive()
    # v1.3.1 (RSI R1, todo.md A.1): kind ∈ {train, meta, scoring, eval} — a "meta" run
    # improves the improver itself, not the target model. Server-side validation (not just
    # a CLI click.Choice) because SDK/plugin callers post here directly too. Unknown kinds
    # fall back to "train" rather than 422ing — additive default, never a hard break for
    # an older/other-language client that starts sending its own custom kind string.
    kind = run.get("kind") or "train"
    if kind not in ("train", "meta", "scoring", "eval"):
        kind = "train"
    db_run = DBRun(
        id=run_id, project_id=project_id, name=run.get("name"),
        status="running", kind=kind, improver_id=run.get("improver_id"),
        parent_run_id=run.get("parent_run_id"),
        created_by=_identity(request), config_hash=run.get("config_hash"),
        code_pointer=run.get("code_pointer"), env_snapshot_id=run.get("env_snapshot_id"),
        created_at=now, updated_at=now,
    )
    db.add(db_run)
    await _emit_event(db, project_id, "run",
                      {"action": "started", "run_id": run_id, "name": run.get("name"),
                       "kind": kind})
    _audit(db, _identity(request), "run.create", project_id,
           {"run_id": run_id, "kind": kind}, status_code=201)
    await db.commit()
    return {"status": "created", "id": run_id}


@router.get("/api/runs")
async def list_runs(project_id: Optional[str] = None, status: Optional[str] = None,
                    parent_run_id: Optional[str] = None, kind: Optional[str] = None,
                    limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)):
    stmt = select(DBRun).order_by(DBRun.created_at.desc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    if status:
        stmt = stmt.where(DBRun.status == status)
    if parent_run_id:
        stmt = stmt.where(DBRun.parent_run_id == parent_run_id)
    if kind:  # v1.3.1
        stmt = stmt.where(DBRun.kind == kind)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"runs": [_run_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/api/runs/{run_id}")
async def get_run(run_id: str, db: AsyncSession = Depends(get_session)):
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    commit_rows = (await db.execute(
        select(DBRunCommit.commit_hash).where(DBRunCommit.run_id == run_id)
    )).scalars().all()
    d = _run_to_dict(r)
    d["commit_hashes"] = commit_rows
    return d


# Caps how many linked commits a run-summary resolves trees/metrics for -- bound the
# response size, never silently drop data without saying so (reports total_commits too).
_RUN_SUMMARY_MAX_COMMITS = 20
_RUN_SUMMARY_MAX_LINEAGE_DEPTH = 10


@router.get("/api/runs/{run_id}/summary")
async def get_run_summary(run_id: str, db: AsyncSession = Depends(get_session)):
    """One aggregate request for the WebUI run-detail view — lineage chain, linked
    commits, a SERVER-COMPUTED semantic summary over the two most recent commits' trees,
    and the env_snapshot_id/avh_object_id pointers. Replaces N individual
    GET /api/commits/{hash} calls."""
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")

    # Lineage chain: walk parent_run_id upward, same depth bound the client used.
    lineage = []
    cursor = r
    seen_ids = set()
    for _ in range(_RUN_SUMMARY_MAX_LINEAGE_DEPTH):
        if cursor.id in seen_ids:
            break  # pragma: no cover - defensive: parent_run_id cycles cannot be created through the API
        seen_ids.add(cursor.id)
        lineage.append({"id": cursor.id, "name": cursor.name, "status": cursor.status})
        if not cursor.parent_run_id:
            break
        cursor = (await db.execute(
            select(DBRun).where(DBRun.id == cursor.parent_run_id)
        )).scalar_one_or_none()
        if cursor is None:  # pragma: no cover - parent_run_id is a foreign key, so a dangling parent cannot exist
            break

    commit_hashes = (await db.execute(
        select(DBRunCommit.commit_hash).where(DBRunCommit.run_id == run_id)
    )).scalars().all()
    total_commits = len(commit_hashes)

    commit_rows = []
    if commit_hashes:
        commit_rows = (await db.execute(
            select(DBCommit)
            .where(DBCommit.hash.in_(commit_hashes))
            .order_by(DBCommit.timestamp.desc())
            .limit(_RUN_SUMMARY_MAX_COMMITS)
        )).scalars().all()

    commits_out = [
        {"hash": c.hash, "message": c.message, "metrics": c.metrics or {},
         "timestamp": c.timestamp.isoformat() if c.timestamp else None}
        for c in commit_rows
    ]

    semantic_summary = None
    if len(commit_rows) >= 2:
        newest, previous = commit_rows[0], commit_rows[1]
        old_tree = await resolve_tree(db, previous.root_tree_hash) if previous.root_tree_hash else {}
        new_tree = await resolve_tree(db, newest.root_tree_hash) if newest.root_tree_hash else {}
        semantic_summary = _summarize_tree_diff(old_tree, new_tree)

    return {
        "run": _run_to_dict(r),
        "lineage": lineage,
        "commits": commits_out,
        "total_commits": total_commits,
        "semantic_summary": semantic_summary,
        "env_snapshot_id": r.env_snapshot_id,
        "avh_object_id": r.avh_object_id,
    }


# Full per-commit metric series and full lineage chain, both cursor-paginated --
# `/summary` keeps its capped inline copy; these exist for paging past the cap.
_RUN_METRICS_DEFAULT_LIMIT = 50
_RUN_METRICS_MAX_LIMIT = 500
_RUN_LINEAGE_DEFAULT_DEPTH = 50
_RUN_LINEAGE_MAX_DEPTH = 500


def _encode_run_commit_cursor(created_at: datetime, commit_hash: str) -> str:

    raw = f"{created_at.isoformat()}|{commit_hash}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_run_commit_cursor(cursor: str) -> tuple[datetime, str]:

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        ts_str, chash = raw.split("|", 1)
        return datetime.fromisoformat(ts_str), chash
    except Exception:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: {cursor!r}")


@router.get("/api/runs/{run_id}/metrics")
async def get_run_metrics(run_id: str, limit: int = _RUN_METRICS_DEFAULT_LIMIT,
                          cursor: Optional[str] = None,
                          db: AsyncSession = Depends(get_session)):
    """The full per-commit metric series for a run, oldest-linked-first (chart order),
    cursor-paginated. The uncapped complement to `/summary`'s capped, newest-first copy."""
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    limit = max(1, min(limit, _RUN_METRICS_MAX_LIMIT))

    stmt = (
        select(DBRunCommit.created_at, DBCommit)
        .join(DBCommit, DBCommit.hash == DBRunCommit.commit_hash)
        .where(DBRunCommit.run_id == run_id)
        .order_by(DBRunCommit.created_at.asc(), DBRunCommit.commit_hash.asc())
    )
    if cursor:
        cur_ts, cur_hash = _decode_run_commit_cursor(cursor)
        stmt = stmt.where(
            or_(DBRunCommit.created_at > cur_ts,
                and_(DBRunCommit.created_at == cur_ts, DBRunCommit.commit_hash > cur_hash))
        )
    rows = (await db.execute(stmt.limit(limit))).all()

    points = [
        {"hash": c.hash, "message": c.message, "metrics": c.metrics or {},
         "timestamp": c.timestamp.isoformat() if c.timestamp else None,
         "linked_at": linked_at.isoformat() if linked_at else None}
        for linked_at, c in rows
    ]
    next_cursor = (
        _encode_run_commit_cursor(rows[-1][0], rows[-1][1].hash) if len(rows) == limit else None
    )
    return {"run_id": run_id, "points": points, "limit": limit, "next_cursor": next_cursor}


@router.get("/api/runs/{run_id}/lineage")
async def get_run_lineage(run_id: str, depth: int = _RUN_LINEAGE_DEFAULT_DEPTH,
                          cursor: Optional[str] = None,
                          db: AsyncSession = Depends(get_session)):
    """The full parent_run_id chain, depth- and cursor-bounded per page -- the uncapped
    complement to `/summary`'s capped copy. `cursor` (a run id) resumes the walk from
    that run inclusive."""
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    if depth < 1 or depth > _RUN_LINEAGE_MAX_DEPTH:
        raise HTTPException(status_code=422,
                            detail=f"depth must be between 1 and {_RUN_LINEAGE_MAX_DEPTH}")

    node = r if not cursor else await _fetch_run(db, cursor)
    if cursor and node is None:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: unknown run {cursor!r}")

    chain: list = []
    seen: set = set()
    while len(chain) < depth:
        if node is None or node.id in seen:
            node = None
            break
        seen.add(node.id)
        chain.append({"id": node.id, "name": node.name, "status": node.status,
                      "project_id": node.project_id, "parent_run_id": node.parent_run_id})
        if not node.parent_run_id:
            node = None
            break
        node = await _fetch_run(db, node.parent_run_id)

    # `node` still points at the next unconsumed run only when the loop stopped because
    # the depth cap was hit — root/missing-parent/cycle all leave it None above, meaning
    # this page is the end of the chain.
    next_cursor = node.id if (len(chain) == depth and node is not None) else None
    return {"run_id": run_id, "lineage": chain, "next_cursor": next_cursor}


@router.post("/api/runs/{run_id}/policy-outcome")
async def set_run_policy_outcome(run_id: str, request: Request,
                                 body: Dict[str, Any] = Body(...),
                                 db: AsyncSession = Depends(get_session)):
    """Records the most recent `av promote`/`enforce_policy` decision for this run's
    active commit -- best-effort telemetry, never a gate itself."""
    decision = body.get("decision")
    if decision not in ("allow", "deny"):
        raise HTTPException(status_code=422, detail="decision must be 'allow' or 'deny'")
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    outcome = {"decision": decision, "rule": body.get("rule"), "at": utcnow_naive().isoformat()}
    r.policy_outcome = outcome
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.policy_outcome", r.project_id,
          {"run_id": run_id, **outcome}, status_code=200)
    await db.commit()
    return {"status": "recorded", "run_id": run_id, "policy_outcome": outcome}


@router.post("/api/runs/{run_id}/integrity-signals")
async def set_run_integrity_signals(run_id: str, request: Request,
                                    body: Dict[str, Any] = Body(...),
                                    db: AsyncSession = Depends(get_session)):
    """Records metric-gaming detection signals for a run -- `av run integrity-check`
    computes these client-side and reports them here, same best-effort telemetry
    contract as `policy-outcome` above."""
    signals = body.get("signals")
    if not isinstance(signals, dict):
        raise HTTPException(status_code=422, detail="signals must be a JSON object")
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    r.integrity_signals = signals
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.integrity_signals", r.project_id,
          {"run_id": run_id}, status_code=200)
    await db.commit()
    return {"status": "recorded", "run_id": run_id, "integrity_signals": signals}


@router.post("/api/runs/{run_id}/plan")
async def link_run_plan(run_id: str, request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Attaches an experiment plan to a run -- can happen at `av run start --plan ID` or
    any time after via `av plan attach`, since planning happens both before and mid-run."""
    plan_id = body.get("plan_id")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    plan = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=422, detail=f"Unknown plan: {plan_id}")
    r.plan_id = plan_id
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.plan_attach", r.project_id,
          {"run_id": run_id, "plan_id": plan_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "plan_id": plan_id}


@router.post("/api/runs/{run_id}/budget")
async def link_run_budget(run_id: str, request: Request, body: Dict[str, Any] = Body(...),
                          db: AsyncSession = Depends(get_session)):
    """Attaches a budget account to a run, same optional/anytime pattern as plan linking."""
    budget_id = body.get("budget_id")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    budget = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if not budget:
        raise HTTPException(status_code=422, detail=f"Unknown budget: {budget_id}")
    r.budget_id = budget_id
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.budget_attach", r.project_id,
          {"run_id": run_id, "budget_id": budget_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "budget_id": budget_id}


@router.post("/api/runs/{run_id}/avh")
async def link_run_avh(run_id: str, request: Request,
                       body: Dict[str, Any] = Body(...),
                       db: AsyncSession = Depends(get_session)):
    """Explicit, OPT-IN pointer from a run to a published `.avh` context-memory object --
    set only by `av handoff --publish`, never implicitly. The object itself must already
    be uploaded via POST /api/objects/{hash} before this call links it."""
    avh_object_id = body.get("avh_object_id")
    if not avh_object_id or not re.match(r"^[a-f0-9]{64}$", avh_object_id):
        raise HTTPException(status_code=422, detail="avh_object_id must be a sha256 hex hash")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    avh_exists_stmt = select(DBObject.hash).where(DBObject.hash == avh_object_id)
    cas_tenant_id = _cas_tenant_id(request)
    if cas_tenant_id is not None:
        avh_exists_stmt = avh_exists_stmt.where(DBObject.tenant_id == cas_tenant_id)
    exists = (await db.execute(avh_exists_stmt)).scalar_one_or_none()
    if not exists:
        raise HTTPException(status_code=422,
                            detail="avh_object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    r.avh_object_id = avh_object_id
    _audit(db, _identity(request), "run.avh_publish", r.project_id,
           {"run_id": run_id, "avh_object_id": avh_object_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "avh_object_id": avh_object_id}


@router.post("/api/runs/{run_id}/complete")
async def complete_run(run_id: str, request: Request,
                       body: Dict[str, Any] = Body(default={}),
                       db: AsyncSession = Depends(get_session)):
    return await _finish_run(run_id, request, "completed", body, db)


@router.post("/api/runs/{run_id}/fail")
async def fail_run(run_id: str, request: Request,
                   body: Dict[str, Any] = Body(default={}),
                   db: AsyncSession = Depends(get_session)):
    return await _finish_run(run_id, request, "failed", body, db)


async def _finish_run(run_id: str, request: Request, status: str, body: dict, db: AsyncSession):
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    r.status = status
    r.completed_at = utcnow_naive()
    r.updated_at = r.completed_at
    if isinstance(body, dict) and body.get("metrics_summary"):
        r.metrics_summary = {**(r.metrics_summary or {}), **body["metrics_summary"]}
    await _emit_event(db, r.project_id, "run", {"action": status, "run_id": run_id})
    _audit(db, _identity(request), f"run.{status}", r.project_id, {"run_id": run_id}, status_code=200)
    await db.commit()
    return {"status": status, "id": run_id}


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

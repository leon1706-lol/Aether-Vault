"""Part of the registry server: knowledge."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBBlackboardEntry, DBCausalLink, DBChangeSet, DBCritique, DBLessons, DBReview, DBStrategyEntry, _new_uuid, utcnow_naive
from sqlalchemy import String, cast, or_, select
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _fetch_improver, _object_exists, _read_cas_text, _require_uploaded_object_id
from ..services.events import _emit_event
from ..services.auth import _identity, require_scope
from ..database import get_session
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# RSI R4 (v1.3.1): causal graphs, strategy memory, distilled lessons, cross-run search,
# reviewer gate, critiques, shared blackboard.
# ---------------------------------------------------------------------------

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


# --- Strategy memory -----------------------------------------------------------

@router.post("/api/strategy")
async def create_strategy_entry(request: Request, body: Dict[str, Any] = Body(...),
                                db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    technique = body.get("technique")
    outcome = body.get("outcome")
    if not project_id or not technique or outcome not in ("worked", "failed", "inconclusive"):
        raise HTTPException(status_code=422,
                            detail="project_id, technique, and outcome "
                                   "('worked'|'failed'|'inconclusive') are required")
    entry_id = body.get("id") or _new_uuid()
    row = DBStrategyEntry(id=entry_id, project_id=project_id, technique=technique,
                          hyperparameters=body.get("hyperparameters"), data_mix=body.get("data_mix"),
                          outcome=outcome, run_ids=body.get("run_ids") or [],
                          created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "strategy.add", project_id, {"strategy_id": entry_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": entry_id}


def _strategy_to_dict(r: DBStrategyEntry) -> dict:
    return {"id": r.id, "project_id": r.project_id, "technique": r.technique,
            "hyperparameters": r.hyperparameters, "data_mix": r.data_mix,
            "outcome": r.outcome, "run_ids": r.run_ids or [], "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/api/strategy")
async def search_strategy(project_id: Optional[str] = None, technique: Optional[str] = None,
                          outcome: Optional[str] = None, q: Optional[str] = None,
                          limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_session)):
    """`q` is a case-insensitive substring match over `technique`, `outcome` and the hyperparameter / data-mix JSON,
    without a full-text engine for what is, in practice, a small table."""
    stmt = select(DBStrategyEntry).order_by(DBStrategyEntry.created_at.desc())
    if project_id:
        stmt = stmt.where(DBStrategyEntry.project_id == project_id)
    if technique:
        stmt = stmt.where(DBStrategyEntry.technique == technique)
    if outcome:
        stmt = stmt.where(DBStrategyEntry.outcome == outcome)
    if q:
        like = f"%{_like_escape(q)}%"
        stmt = stmt.where(or_(
            DBStrategyEntry.technique.ilike(like, escape="\\"), DBStrategyEntry.outcome.ilike(like, escape="\\"),
            cast(DBStrategyEntry.hyperparameters, String).ilike(like, escape="\\"),
            cast(DBStrategyEntry.data_mix, String).ilike(like, escape="\\")))
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"entries": [_strategy_to_dict(r) for r in rows]}


# --- Distilled lessons -----------------------------------------------------------

@router.post("/api/lessons")
async def create_lessons(request: Request, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    lessons_id = body.get("id") or _new_uuid()
    row = DBLessons(id=lessons_id, project_id=project_id, object_id=object_id,
                    created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "lessons.update", project_id, {"lessons_id": lessons_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": lessons_id}


def _lessons_to_dict(r: DBLessons) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/lessons")
async def search_lessons(project_id: str, q: Optional[str] = None, limit: int = Query(20, ge=1, le=200),
                         request: Request = None, db: AsyncSession = Depends(get_session)):
    """Lessons versions, newest first. `q` keeps those whose document text contains it (case-insensitive); the
    documents are CAS objects, so only the newest 200 versions are read."""
    rows = (await db.execute(
        select(DBLessons).where(DBLessons.project_id == project_id)
        .order_by(DBLessons.created_at.desc()).limit(200))).scalars().all()
    tenant_id = _cas_tenant_id(request)
    needle = (q or "").lower()
    found = []
    for row in rows:
        if needle:
            text = await _read_cas_text(db, row.object_id, tenant_id) or ""
            if needle not in text.lower():
                continue
        found.append(_lessons_to_dict(row))
        if len(found) >= limit:
            break
    return {"lessons": found}


@router.get("/api/lessons/latest")
async def get_latest_lessons(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBLessons).where(DBLessons.project_id == project_id)
        .order_by(DBLessons.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No lessons object published for this project")
    return _lessons_to_dict(row)


@router.get("/api/lessons/{lessons_id}")
async def get_lessons(lessons_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBLessons).where(DBLessons.id == lessons_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Lessons object not found")
    return _lessons_to_dict(row)


# --- Reviewer gate + critiques (todo.md H.34/H.35) --------------------------------

async def _reviewable_target(target_type: str, target_id: str, db: AsyncSession):
    """Returns (project_id, proposer_identity) for a change_set or improver target, or
    raises 404/422. `proposer_identity` is who self-review is checked against."""
    if target_type == "change_set":
        row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == target_id))).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Change set not found")
        return row.project_id, row.created_by
    if target_type == "improver":
        row = await _fetch_improver(db, target_id)
        if not row:
            raise HTTPException(status_code=404, detail="Improver version not found")
        return row.project_id, row.created_by
    raise HTTPException(status_code=422, detail="target_type must be 'change_set' or 'improver'")


@router.post("/api/reviews", dependencies=[Depends(require_scope("review"))])
async def create_review(request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Requires the `review` scope. The reviewer must NOT be the target's own proposer --
    a self-review is rejected with 422, not silently accepted. `target_type` ∈
    {"change_set","improver"}: `av improver promote`'s dual gate checks reviews against
    the candidate improver id directly."""
    decision = body.get("decision")
    target_type = body.get("target_type")
    target_id = body.get("target_id")
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=422, detail="decision must be 'approve' or 'reject'")
    if not target_id:
        raise HTTPException(status_code=422, detail="target_id is required")
    project_id, proposer = await _reviewable_target(target_type, target_id, db)
    reviewer = _identity(request)
    if reviewer is not None and reviewer == proposer:
        raise HTTPException(status_code=422, detail="A target's own proposer cannot review it")
    review_id = _new_uuid()
    row = DBReview(id=review_id, project_id=project_id, target_type=target_type,
                   target_id=target_id, reviewer=reviewer, decision=decision,
                   comment=body.get("comment"), created_at=utcnow_naive())
    db.add(row)
    await _emit_event(db, project_id, "review",
                      {"action": decision, "target_type": target_type, "target_id": target_id,
                       "review_id": review_id})
    _audit(db, reviewer, f"review.{decision}", project_id,
          {"target_type": target_type, "target_id": target_id, "review_id": review_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": review_id, "decision": decision}


@router.get("/api/reviews")
async def list_reviews(target_type: Optional[str] = None, target_id: Optional[str] = None,
                       limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                       db: AsyncSession = Depends(get_session)):
    stmt = select(DBReview).order_by(DBReview.created_at.desc())
    if target_type:
        stmt = stmt.where(DBReview.target_type == target_type)
    if target_id:
        stmt = stmt.where(DBReview.target_id == target_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"reviews": [
        {"id": r.id, "target_type": r.target_type, "target_id": r.target_id,
         "reviewer": r.reviewer, "decision": r.decision, "comment": r.comment,
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in rows]}


@router.post("/api/critiques")
async def create_critique(request: Request, body: Dict[str, Any] = Body(...),
                          db: AsyncSession = Depends(get_session)):
    objection = body.get("objection")
    target_type = body.get("target_type")
    target_id = body.get("target_id")
    if not objection:
        raise HTTPException(status_code=422, detail="objection is required")
    project_id, _proposer = await _reviewable_target(target_type, target_id, db)
    critique_id = _new_uuid()
    now = utcnow_naive()
    row = DBCritique(id=critique_id, project_id=project_id, target_type=target_type,
                     target_id=target_id, author=_identity(request), objection=objection,
                     status="open", created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "review",
                      {"action": "critiqued", "target_type": target_type, "target_id": target_id,
                       "critique_id": critique_id})
    _audit(db, _identity(request), "critique.raise", project_id,
          {"target_type": target_type, "target_id": target_id, "critique_id": critique_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": critique_id}


def _critique_to_dict(r: DBCritique) -> dict:
    return {"id": r.id, "target_type": r.target_type, "target_id": r.target_id,
            "author": r.author, "objection": r.objection, "status": r.status,
            "resolution": r.resolution,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/critiques")
async def list_critiques(target_type: Optional[str] = None, target_id: Optional[str] = None,
                         status: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                         db: AsyncSession = Depends(get_session)):
    stmt = select(DBCritique).order_by(DBCritique.created_at.desc())
    if target_type:
        stmt = stmt.where(DBCritique.target_type == target_type)
    if target_id:
        stmt = stmt.where(DBCritique.target_id == target_id)
    if status:
        stmt = stmt.where(DBCritique.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"critiques": [_critique_to_dict(r) for r in rows]}


async def _set_critique_status(critique_id: str, new_status: str, request: Request,
                               body: dict, db: AsyncSession):
    row = (await db.execute(select(DBCritique).where(DBCritique.id == critique_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Critique not found")
    if row.status != "open":
        raise HTTPException(status_code=409, detail=f"Critique is already '{row.status}'")
    row.status = new_status
    row.resolution = body.get("resolution")
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), f"critique.{new_status}", row.project_id,
          {"critique_id": critique_id}, status_code=200)
    await db.commit()
    return _critique_to_dict(row)


@router.post("/api/critiques/{critique_id}/resolve")
async def resolve_critique(critique_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                           db: AsyncSession = Depends(get_session)):
    return await _set_critique_status(critique_id, "resolved", request, body, db)


@router.post("/api/critiques/{critique_id}/waive", dependencies=[Depends(require_scope("review"))])
async def waive_critique(critique_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                         db: AsyncSession = Depends(get_session)):
    """Waiving (as opposed to resolving) means the objection stands but is deliberately
    overridden -- requires the `review` scope, and is audited like every mutation."""
    return await _set_critique_status(critique_id, "waived", request, body, db)


# --- Shared blackboard (todo.md H.36) ----------------------------------------------

@router.post("/api/blackboard")
async def post_blackboard_entry(request: Request, body: Dict[str, Any] = Body(...),
                                db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    claim = body.get("claim")
    if not project_id or not claim:
        raise HTTPException(status_code=422, detail="project_id and claim are required")
    entry_id = _new_uuid()
    now = utcnow_naive()
    row = DBBlackboardEntry(id=entry_id, project_id=project_id, claim=claim,
                            author=_identity(request), evidence=body.get("evidence") or [],
                            status="open", created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "blackboard", {"action": "posted", "entry_id": entry_id})
    _audit(db, _identity(request), "blackboard.post", project_id, {"entry_id": entry_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": entry_id}


def _blackboard_to_dict(r: DBBlackboardEntry) -> dict:
    return {"id": r.id, "project_id": r.project_id, "claim": r.claim, "author": r.author,
            "evidence": r.evidence or [], "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/blackboard")
async def list_blackboard(project_id: Optional[str] = None, status: Optional[str] = None,
                          limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                          db: AsyncSession = Depends(get_session)):
    stmt = select(DBBlackboardEntry).order_by(DBBlackboardEntry.created_at.desc())
    if project_id:
        stmt = stmt.where(DBBlackboardEntry.project_id == project_id)
    if status:
        stmt = stmt.where(DBBlackboardEntry.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"entries": [_blackboard_to_dict(r) for r in rows]}


@router.post("/api/blackboard/{entry_id}/resolve")
async def resolve_blackboard_entry(entry_id: str, request: Request,
                                   db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBBlackboardEntry).where(DBBlackboardEntry.id == entry_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Blackboard entry not found")
    row.status = "resolved"
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), "blackboard.resolve", row.project_id, {"entry_id": entry_id},
          status_code=200)
    await db.commit()
    return _blackboard_to_dict(row)

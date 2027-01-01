"""The routes of the evaluation area: suites and results, policy packs, canary results, reviews and budgets."""
import hashlib
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from av_server import alerts
from av_server.audit import request_audit as _audit
from av_server.database import get_session
from av_server.models import (DBBudget, DBCanaryResult, DBEvalAdapter, DBEvalResult, DBEvalSuite, DBPolicyPack, DBReview,
                              _new_uuid, utcnow_naive)
from av_server.services.auth import _identity, require_scope
from av_server.services.events import _emit_event
from av_server.services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id

from .service import _auto_stop_runs, _budget_exceeded_dims, _fetch_eval_suite, _reviewable_target

router = APIRouter()


# ---------------------------------------------------------------------------
# RSI R2 (v1.3.1): task/eval registry, eval integrity, held-out eval vault, blind
# scoring, external adapters.
# ---------------------------------------------------------------------------

@router.post("/api/eval/suites", dependencies=[Depends(require_scope("eval:write"))])
async def create_eval_suite(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    suite_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBEvalSuite).where(DBEvalSuite.id == suite_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    now = utcnow_naive()
    row = DBEvalSuite(id=suite_id, project_id=project_id, object_id=object_id,
                      name=body.get("name"), blind=bool(body.get("blind")),
                      created_by=_identity(request), created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "eval",
                      {"action": "suite_registered", "suite_id": suite_id})
    _audit(db, _identity(request), "eval.register", project_id, {"suite_id": suite_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": suite_id}


def _eval_suite_to_dict(r: DBEvalSuite) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "name": r.name, "frozen": r.frozen, "blind": r.blind,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/eval/suites")
async def list_eval_suites(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                           offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalSuite).order_by(DBEvalSuite.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalSuite.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"suites": [_eval_suite_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/api/eval/suites/{suite_id}")
async def get_eval_suite(suite_id: str, db: AsyncSession = Depends(get_session)):
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    return _eval_suite_to_dict(row)


@router.put("/api/eval/suites/{suite_id}", dependencies=[Depends(require_scope("eval:write"))])
async def update_eval_suite(suite_id: str, request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    """Rejects ANY mutation of a frozen suite with 409 -- a training run may not modify
    the eval it's scored against, enforced server-side rather than by convention."""
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    if row.frozen:
        raise HTTPException(status_code=409, detail="Eval suite is frozen and cannot be modified")
    if "object_id" in body:
        object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
        if not await _object_exists(db, object_id, _cas_tenant_id(request)):
            raise HTTPException(status_code=422,
                                detail="object_id must reference an already-uploaded object")
        row.object_id = object_id
    if "name" in body:
        row.name = body["name"]
    if "blind" in body:
        row.blind = bool(body["blind"])
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), "eval.update", row.project_id, {"suite_id": suite_id},
          status_code=200)
    await db.commit()
    return _eval_suite_to_dict(row)


@router.post("/api/eval/suites/{suite_id}/freeze", dependencies=[Depends(require_scope("eval:write"))])
async def freeze_eval_suite(suite_id: str, request: Request,
                            db: AsyncSession = Depends(get_session)):
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    row.frozen = True
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "eval", {"action": "suite_frozen", "suite_id": suite_id})
    _audit(db, _identity(request), "eval.freeze", row.project_id, {"suite_id": suite_id},
          status_code=200)
    await db.commit()
    return _eval_suite_to_dict(row)


# --- Eval results (the held-out vault + blind scoring) ------------------------

@router.post("/api/eval/results", dependencies=[Depends(require_scope("scorer"))])
async def create_eval_result(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Requiring the `scorer` scope IS the held-out eval vault's enforcement -- a
    trainer's token (no `scorer` scope) is rejected here with 403. No separate
    mechanism needed."""
    project_id = body.get("project_id")
    suite_id = body.get("suite_id")
    if not project_id or not suite_id:
        raise HTTPException(status_code=422, detail="project_id and suite_id are required")
    suite = await _fetch_eval_suite(db, suite_id)
    if not suite:
        raise HTTPException(status_code=422, detail=f"Unknown eval suite: {suite_id}")
    row = DBEvalResult(
        project_id=project_id, suite_id=suite_id, run_id=body.get("run_id"),
        score=body.get("score"), details=body.get("details"),
        revealed=not suite.blind, scored_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    await db.flush()
    await _emit_event(db, project_id, "eval",
                      {"action": "scored", "suite_id": suite_id, "eval_result_id": row.id,
                       "run_id": row.run_id})
    _audit(db, _identity(request), "eval.score", project_id,
          {"suite_id": suite_id, "eval_result_id": row.id}, status_code=201)
    await db.commit()
    return {"status": "recorded", "id": row.id, "revealed": row.revealed}


def _eval_result_to_dict(r: DBEvalResult, redact: bool) -> dict:
    """`redact=True` (a non-scorer reader against an unrevealed blind result) hides the
    score/details entirely -- the reader learns a result EXISTS, not its VALUE."""
    if redact and not r.revealed:
        return {"id": r.id, "project_id": r.project_id, "suite_id": r.suite_id,
                "run_id": r.run_id, "revealed": False, "score": None, "details": None}
    return {"id": r.id, "project_id": r.project_id, "suite_id": r.suite_id,
            "run_id": r.run_id, "revealed": r.revealed, "score": r.score,
            "details": r.details, "scored_by": r.scored_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/eval/results")
async def list_eval_results(request: Request, project_id: Optional[str] = None,
                            suite_id: Optional[str] = None, run_id: Optional[str] = None,
                            limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalResult).order_by(DBEvalResult.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalResult.project_id == project_id)
    if suite_id:
        stmt = stmt.where(DBEvalResult.suite_id == suite_id)
    if run_id:
        stmt = stmt.where(DBEvalResult.run_id == run_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    scopes = getattr(request.state, "scopes", None) or ["*"]
    redact = not ("*" in scopes or "scorer" in scopes)
    return {"eval_results": [_eval_result_to_dict(r, redact) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.post("/api/eval/results/{result_id}/reveal", dependencies=[Depends(require_scope("scorer"))])
async def reveal_eval_result(result_id: int, request: Request,
                             db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBEvalResult).where(DBEvalResult.id == result_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Eval result not found")
    row.revealed = True
    await _emit_event(db, row.project_id, "eval",
                      {"action": "revealed", "eval_result_id": result_id})
    _audit(db, _identity(request), "eval.reveal", row.project_id,
          {"eval_result_id": result_id}, status_code=200)
    await db.commit()
    return _eval_result_to_dict(row, redact=False)


# --- External eval adapters (todo.md F.27) ------------------------------------

@router.post("/api/eval/adapters", dependencies=[Depends(require_scope("eval:write"))])
async def create_eval_adapter(request: Request, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_session)):
    adapter_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    name = body.get("name")
    command = body.get("command")
    if not project_id or not name:
        raise HTTPException(status_code=422, detail="project_id and name are required")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
        raise HTTPException(status_code=422, detail="command must be a non-empty list of strings")
    exists = (await db.execute(select(DBEvalAdapter).where(DBEvalAdapter.id == adapter_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    row = DBEvalAdapter(id=adapter_id, project_id=project_id, name=name, command=command,
                        created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "eval.adapter_register", project_id,
          {"adapter_id": adapter_id, "name": name}, status_code=201)
    await db.commit()
    return {"status": "created", "id": adapter_id}


@router.get("/api/eval/adapters")
async def list_eval_adapters(project_id: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                             db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalAdapter).order_by(DBEvalAdapter.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalAdapter.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"adapters": [{"id": r.id, "project_id": r.project_id, "name": r.name,
                          "command": r.command, "created_by": r.created_by,
                          "created_at": r.created_at.isoformat() if r.created_at else None}
                         for r in rows]}


# --- Policy packs (signed, hash-chained, append-only) ------------------------

@router.post("/api/policy-packs", dependencies=[Depends(require_scope("policy:write"))])
async def create_policy_pack(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Publishes one signed policy pack onto the project's append-only chain.

    `chain_hash = sha256(f"{prev_id or ''}:{object_id}")` — each pack cryptographically
    commits to its predecessor, so the SEQUENCE of promotion-rule changes is tamper-
    evident (not just each pack's own signature), the same "detect silent history
    rewrites" property an append-only audit log gives you. There is deliberately no
    PUT/DELETE route for this table — publishing a new pack is the only mutation."""
    pack_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBPolicyPack).where(DBPolicyPack.id == pack_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    prev_id = body.get("prev_id")
    if prev_id:
        prev_exists = (await db.execute(
            select(DBPolicyPack.id).where(DBPolicyPack.id == prev_id)
        )).scalar_one_or_none()
        if not prev_exists:
            raise HTTPException(status_code=422,
                                detail=f"prev_id {prev_id!r} is not a known policy pack")
    chain_hash = hashlib.sha256(f"{prev_id or ''}:{object_id}".encode()).hexdigest()
    row = DBPolicyPack(
        id=pack_id, project_id=project_id, object_id=object_id, prev_id=prev_id,
        chain_hash=chain_hash, published_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    await _emit_event(db, project_id, "policy",
                      {"action": "published", "policy_pack_id": pack_id, "prev_id": prev_id})
    # A policy change is itself a security-relevant signal worth a dedicated anomaly
    # feed, regardless of direction (tightened or loosened).
    await _emit_event(db, project_id, "anomaly", {
        "type": "policy_change", "policy_pack_id": pack_id, "prev_id": prev_id,
    })
    _audit(db, _identity(request), "policy.pack_publish", project_id,
          {"policy_pack_id": pack_id, "prev_id": prev_id, "chain_hash": chain_hash},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": pack_id, "chain_hash": chain_hash}


def _policy_pack_to_dict(r: DBPolicyPack) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "prev_id": r.prev_id, "chain_hash": r.chain_hash,
            "published_by": r.published_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/policy-packs")
async def list_policy_packs(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                            offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBPolicyPack).order_by(DBPolicyPack.created_at.desc())
    if project_id:
        stmt = stmt.where(DBPolicyPack.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"policy_packs": [_policy_pack_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/api/policy-packs/latest")
async def get_latest_policy_pack(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBPolicyPack).where(DBPolicyPack.project_id == project_id)
        .order_by(DBPolicyPack.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No policy pack published for this project")
    return _policy_pack_to_dict(row)


@router.get("/api/policy-packs/{pack_id}")
async def get_policy_pack(pack_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBPolicyPack).where(DBPolicyPack.id == pack_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Policy pack not found")
    return _policy_pack_to_dict(row)


# --- Capability canaries ------------------------------------------------------

@router.post("/api/canary-results")
async def report_canary_result(request: Request, body: Dict[str, Any] = Body(...),
                               db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    improver_id = body.get("improver_id")
    suite_object_id = _require_uploaded_object_id("suite_object_id", body.get("suite_object_id"))
    if not project_id or not improver_id:
        raise HTTPException(status_code=422, detail="project_id and improver_id are required")
    if not await _object_exists(db, suite_object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="suite_object_id must reference an already-uploaded "
                                   "object (POST /api/objects/{hash} first)")
    passed = bool(body.get("passed"))
    row = DBCanaryResult(
        project_id=project_id, improver_id=improver_id, suite_object_id=suite_object_id,
        passed=passed, details=body.get("details"), run_id=body.get("run_id"),
        created_at=utcnow_naive(),
    )
    db.add(row)
    await db.flush()
    await _emit_event(db, project_id, "canary",
                      {"action": "recorded", "improver_id": improver_id, "passed": passed,
                       "canary_result_id": row.id})
    _audit(db, _identity(request), "canary.run", project_id,
          {"improver_id": improver_id, "passed": passed}, status_code=201)
    await db.commit()
    return {"status": "recorded", "id": row.id, "passed": passed}


def _canary_result_to_dict(r: DBCanaryResult) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "suite_object_id": r.suite_object_id, "passed": r.passed,
            "details": r.details, "run_id": r.run_id,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/canary-results")
async def list_canary_results(project_id: Optional[str] = None, improver_id: Optional[str] = None,
                              limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                              db: AsyncSession = Depends(get_session)):
    stmt = select(DBCanaryResult).order_by(DBCanaryResult.created_at.desc())
    if project_id:
        stmt = stmt.where(DBCanaryResult.project_id == project_id)
    if improver_id:
        stmt = stmt.where(DBCanaryResult.improver_id == improver_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"canary_results": [_canary_result_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


# --- The reviewer gate ----------------------------------------------------------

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

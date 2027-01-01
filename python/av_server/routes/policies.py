"""Part of the registry server: policies."""


import hashlib
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBCanaryResult, DBPolicyPack, DBProjectFreeze, _new_uuid, utcnow_naive
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id
from ..services.events import _emit_event
from ..services.auth import _identity, require_scope
from sqlalchemy import func, select
from ..database import get_session
from fastapi import APIRouter


router = APIRouter()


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

"""Improver versions, their promotion decision and the change sets that lead to the next version."""


import re
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from av_server.models import DBCanaryResult, DBChangeSet, DBCritique, DBEvent, DBImproverVersion, DBPolicyPack, DBProjectFreeze, DBReview, _new_uuid, utcnow_naive
from av_server.audit import request_audit as _audit
from av_server.services.store import _cas_tenant_id, _fetch_improver, _object_exists, _read_cas_json, _require_uploaded_object_id
from av_server.services.events import _emit_event
from av_server.services.auth import _identity, _principal, require_scope
from av_server import authz as authz_module, org_rules
from sqlalchemy import func, select
from av_server.database import get_session
from fastapi import APIRouter


router = APIRouter()


# --- Improver versions -------------------------------------------------------

@router.post("/api/improvers", dependencies=[Depends(require_scope("improver:write"))])
async def create_improver_version(request: Request, body: Dict[str, Any] = Body(...),
                                  db: AsyncSession = Depends(get_session)):
    """Registers one improver version -- idempotent by client-generated id, same
    lazy/ordering-safe contract as `POST /api/runs`."""
    improver_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    manifest_object_id = _require_uploaded_object_id("manifest_object_id", body.get("manifest_object_id"))
    exists = (await db.execute(
        select(DBImproverVersion).where(DBImproverVersion.id == improver_id)
    )).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, manifest_object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="manifest_object_id must reference an already-uploaded "
                                   "object (POST /api/objects/{hash} first)")
    row = DBImproverVersion(
        id=improver_id, project_id=project_id, manifest_object_id=manifest_object_id,
        parent_id=body.get("parent_id"), created_by=_identity(request),
        created_at=utcnow_naive(),
    )
    db.add(row)
    await _emit_event(db, project_id, "improver",
                      {"action": "registered", "improver_id": improver_id,
                       "parent_id": row.parent_id})
    _audit(db, _identity(request), "improver.register", project_id,
           {"improver_id": improver_id, "parent_id": row.parent_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": improver_id}


def _improver_to_dict(r: DBImproverVersion) -> dict:
    return {"id": r.id, "project_id": r.project_id,
            "manifest_object_id": r.manifest_object_id, "parent_id": r.parent_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@router.get("/api/improvers")
async def list_improver_versions(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                                 offset: int = Query(0, ge=0), db: AsyncSession = Depends(get_session)):
    stmt = select(DBImproverVersion).order_by(DBImproverVersion.created_at.desc())
    if project_id:
        stmt = stmt.where(DBImproverVersion.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"improvers": [_improver_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/api/improvers/{improver_id}")
async def get_improver_version(improver_id: str, db: AsyncSession = Depends(get_session)):
    row = await _fetch_improver(db, improver_id)
    if not row:
        raise HTTPException(status_code=404, detail="Improver version not found")
    return _improver_to_dict(row)


IMPROVER_PROMOTION_EVENT = "improver_promotion"
_BRANCH_NAME = re.compile(r"(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")


async def _evaluate_improver_promotion(db: AsyncSession, row: DBImproverVersion, policy: dict,
                                       tenant_id: str | None) -> tuple[bool, str, Optional[str]]:
    """The server-side dual gate: each rule the project's published policy pack arms for the branch, in order.
    `(allowed, reason, deciding_rule)` on the first denial."""
    if policy.get("require_canaries"):
        latest = (await db.execute(
            select(DBCanaryResult).where(DBCanaryResult.improver_id == row.id).order_by(DBCanaryResult.id.desc()).limit(1)
        )).scalar_one_or_none()
        if latest is None or not latest.passed:
            return False, "require_canaries: no passing canary result found", "require_canaries"
    if policy.get("require_signature"):
        from av_core import signing

        ok, why = signing.verify_object(await _read_cas_json(db, row.manifest_object_id, tenant_id) or {})
        if not ok:
            return False, f"require_signature: {why}", "require_signature"
    if policy.get("require_review"):
        from av_core.review_gate import review_decision

        decisions = list((await db.execute(
            select(DBReview.decision).where(DBReview.target_type == "improver", DBReview.target_id == row.id)
        )).scalars().all())
        open_critiques = (await db.execute(
            select(func.count()).select_from(DBCritique).where(
                DBCritique.target_type == "improver", DBCritique.target_id == row.id, DBCritique.status == "open")
        )).scalar_one()
        ok, why = review_decision(decisions, open_critiques)
        if not ok:
            return False, why or "require_review", "require_review"
    return True, "improver policy satisfied", None


@router.post("/api/improvers/{improver_id}/promote", dependencies=[Depends(require_scope("improver:write"))])
async def promote_improver(improver_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                           db: AsyncSession = Depends(get_session)):
    """The registry's own promotion decision. The policy is the `improver_policies[branch]` entry of the project's latest
    published policy pack, so a client cannot bypass it by editing a local file; `force` needs the `admin` scope and is
    audited. Always answers 200 with `allowed`; the decision is recorded as an `improver_promotion` event
    (`dry_run` evaluates without recording)."""
    row = await _fetch_improver(db, improver_id)
    if not row:
        raise HTTPException(status_code=404, detail="Improver version not found")
    branch = body.get("into_branch", "main")
    if not isinstance(branch, str) or not _BRANCH_NAME.fullmatch(branch):
        raise HTTPException(status_code=422, detail="into_branch must be a plain branch name")
    force, dry_run = bool(body.get("force")), bool(body.get("dry_run"))
    scopes = getattr(request.state, "scopes", None) or ["*"]
    if force and not authz_module.has_scope(scopes, "admin"):
        raise HTTPException(status_code=403, detail={"error": "scope_denied", "required_scope": "admin"})
    tenant_id = _cas_tenant_id(request)
    frozen = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == row.project_id))).scalar_one_or_none()
    pack = (await db.execute(
        select(DBPolicyPack).where(DBPolicyPack.project_id == row.project_id)
        .order_by(DBPolicyPack.created_at.desc()).limit(1))).scalar_one_or_none()
    published = await _read_cas_json(db, pack.object_id, tenant_id) if pack else None
    policy = ((published or {}).get("improver_policies") or {}).get(branch)
    policy = org_rules.stricter_improver_policy(
        policy, await org_rules.of(db, _principal(request).tenant_id), branch)

    if frozen and frozen.frozen:
        allowed, reason, rule = False, f"project is frozen: {frozen.reason or 'no reason given'}", "frozen"
    elif force and policy:
        allowed, reason, rule = True, f"improver policy BYPASSED via force on '{branch}'", "force"
    elif not policy:
        allowed, reason, rule = True, "no improver policy in the published policy pack", None
    else:
        allowed, reason, rule = await _evaluate_improver_promotion(db, row, policy, tenant_id)
    decision = {"improver_id": row.id, "into_branch": branch, "allowed": allowed, "rule": rule, "reason": reason,
                "policy_pack_id": pack.id if pack else None, "decided_by": _identity(request)}
    if dry_run:
        return {**decision, "event_id": None, "dry_run": True}
    event_id = await _emit_event(db, row.project_id, IMPROVER_PROMOTION_EVENT, decision)
    _audit(db, _identity(request), "improver.promote", row.project_id, decision, status_code=200 if allowed else 403)
    await db.commit()
    return {**decision, "event_id": event_id}


@router.get("/api/improver-promotions")
async def list_improver_promotions(project_id: str, into_branch: str = "main", limit: int = Query(20, ge=1, le=200),
                                   db: AsyncSession = Depends(get_session)):
    """The newest allowed promotion for a branch (`current`, what a deployment should run) plus recent decisions."""
    events = (await db.execute(
        select(DBEvent).where(DBEvent.project_id == project_id, DBEvent.kind == IMPROVER_PROMOTION_EVENT)
        .order_by(DBEvent.id.desc()).limit(500))).scalars().all()
    mine = [e for e in events if (e.payload or {}).get("into_branch") == into_branch]
    current = next((e for e in mine if (e.payload or {}).get("allowed")), None)
    shape = lambda e: {"event_id": e.id, "at": e.ts.isoformat() if e.ts else None, **(e.payload or {})}  # noqa: E731
    return {"project_id": project_id, "into_branch": into_branch,
            "current": shape(current) if current else None, "history": [shape(e) for e in mine[:limit]]}


_IMPROVER_LINEAGE_MAX_DEPTH = 500


@router.get("/api/improvers/{improver_id}/lineage")
async def get_improver_lineage(improver_id: str, depth: int = 50, cursor: Optional[str] = None,
                               db: AsyncSession = Depends(get_session)):
    """Parent-chain walk, depth/cursor-bounded with a cycle guard — same shape as
    `GET /api/runs/{id}/lineage` (see that endpoint's docstring for the paging contract)."""
    r = await _fetch_improver(db, improver_id)
    if not r:
        raise HTTPException(status_code=404, detail="Improver version not found")
    if depth < 1 or depth > _IMPROVER_LINEAGE_MAX_DEPTH:
        raise HTTPException(status_code=422,
                            detail=f"depth must be between 1 and {_IMPROVER_LINEAGE_MAX_DEPTH}")

    node = r if not cursor else await _fetch_improver(db, cursor)
    if cursor and node is None:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: unknown improver {cursor!r}")

    chain: list = []
    seen: set = set()
    while len(chain) < depth:
        if node is None or node.id in seen:
            node = None
            break
        seen.add(node.id)
        chain.append(_improver_to_dict(node))
        if not node.parent_id:
            node = None
            break
        node = await _fetch_improver(db, node.parent_id)

    next_cursor = node.id if (len(chain) == depth and node is not None) else None
    return {"improver_id": improver_id, "lineage": chain, "next_cursor": next_cursor}


# --- Change sets (self-edit proposals) ---------------------------------------

@router.post("/api/change-sets", dependencies=[Depends(require_scope("improver:write"))])
async def create_change_set(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    cs_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    risk = body.get("risk")
    if risk is not None and risk not in ("low", "medium", "high"):
        raise HTTPException(status_code=422, detail="risk must be one of low/medium/high")
    now = utcnow_naive()
    row = DBChangeSet(
        id=cs_id, project_id=project_id, improver_id=body.get("improver_id"),
        object_id=object_id, status="proposed", risk=risk,
        created_by=_identity(request), created_at=now, updated_at=now,
    )
    db.add(row)
    await _emit_event(db, project_id, "change_set",
                      {"action": "proposed", "change_set_id": cs_id, "risk": risk})
    _audit(db, _identity(request), "improver.propose", project_id,
          {"change_set_id": cs_id, "risk": risk}, status_code=201)
    await db.commit()
    return {"status": "created", "id": cs_id}


def _change_set_to_dict(r: DBChangeSet) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "object_id": r.object_id, "status": r.status, "risk": r.risk,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


@router.get("/api/change-sets")
async def list_change_sets(project_id: Optional[str] = None, status: Optional[str] = None,
                           improver_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                           offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBChangeSet).order_by(DBChangeSet.created_at.desc())
    if project_id:
        stmt = stmt.where(DBChangeSet.project_id == project_id)
    if status:
        stmt = stmt.where(DBChangeSet.status == status)
    if improver_id:
        stmt = stmt.where(DBChangeSet.improver_id == improver_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"change_sets": [_change_set_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@router.get("/api/change-sets/{cs_id}")
async def get_change_set(cs_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Change set not found")
    return _change_set_to_dict(row)


_CHANGE_SET_TRANSITIONS = {
    "proposed": {"approved", "rejected"},
    "approved": {"applied", "rejected"},
    "applied": {"rolled_back"},
    "rejected": set(),
    "rolled_back": set(),
}


@router.post("/api/change-sets/{cs_id}/status",
         dependencies=[Depends(require_scope("improver:write"))])
async def update_change_set_status(cs_id: str, request: Request,
                                   body: Dict[str, Any] = Body(...),
                                   db: AsyncSession = Depends(get_session)):
    """Transitions a change set's lifecycle state. Only the transitions declared in
    `_CHANGE_SET_TRANSITIONS` are legal (proposed -> approved|rejected -> applied ->
    rolled_back) — an illegal jump (e.g. straight to "applied") is a 422, not a silent
    overwrite, so `av improver apply` can never apply something nobody approved."""
    new_status = body.get("status")
    row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Change set not found")
    allowed = _CHANGE_SET_TRANSITIONS.get(row.status, set())
    if new_status not in allowed:
        raise HTTPException(
            status_code=422,
            detail=f"Cannot transition change set from '{row.status}' to '{new_status!r}' "
                   f"(allowed: {sorted(allowed) or 'none — terminal state'})",
        )
    row.status = new_status
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "change_set",
                      {"action": new_status, "change_set_id": cs_id})
    _audit(db, _identity(request), f"improver.{new_status}", row.project_id,
          {"change_set_id": cs_id}, status_code=200)
    await db.commit()
    return {"status": "updated", "id": cs_id, "new_status": new_status}

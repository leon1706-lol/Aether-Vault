"""Part of the registry server: evaluation."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from ..models import DBEvalAdapter, DBEvalResult, DBEvalSuite, _new_uuid, utcnow_naive
from ..audit import request_audit as _audit
from ..services.store import _cas_tenant_id, _object_exists, _require_uploaded_object_id
from ..services.events import _emit_event
from ..services.auth import _identity, require_scope
from sqlalchemy import func, select
from ..database import get_session
from fastapi import APIRouter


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


async def _fetch_eval_suite(db: AsyncSession, suite_id: str) -> Optional[DBEvalSuite]:
    return (await db.execute(select(DBEvalSuite).where(DBEvalSuite.id == suite_id))).scalar_one_or_none()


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

"""Part of the registry server: the project freeze. Policy packs and canary results are the evaluation area's."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, Request
from ..models import DBProjectFreeze, utcnow_naive
from ..audit import request_audit as _audit
from ..services.events import _emit_event
from ..services.auth import _identity, require_scope
from sqlalchemy import select
from ..database import get_session
from fastapi import APIRouter


router = APIRouter()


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

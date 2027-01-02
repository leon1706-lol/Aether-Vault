"""What the evaluation routes need beside the request itself."""
from __future__ import annotations

from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from av_server.models import DBBudget, DBChangeSet, DBEvalSuite, DBRun, utcnow_naive
from av_server.services.events import _emit_event
from av_server.services.store import _fetch_improver

from ..rules import exceeded_dims


async def _fetch_eval_suite(db: AsyncSession, suite_id: str) -> Optional[DBEvalSuite]:
    return (await db.execute(select(DBEvalSuite).where(DBEvalSuite.id == suite_id))).scalar_one_or_none()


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


def _budget_exceeded_dims(row: DBBudget) -> List[str]:
    return exceeded_dims(row.compute_seconds_used, row.compute_seconds_limit, row.storage_bytes_used,
                         row.storage_bytes_limit, row.steps_used, row.step_limit)


async def _auto_stop_runs(db: AsyncSession, row: DBBudget, dims: List[str]) -> List[str]:
    """Stops the running runs a budget covers: the one run (`scope == "run"`) or the run and all its descendants
    (`"lineage"`). Returns the ids stopped; same status/event as `POST /api/runs/{id}/stop`."""
    wanted, frontier = {row.scope_ref}, [row.scope_ref]
    if row.scope == "lineage":
        while frontier and len(wanted) < 5000:
            kids = (await db.execute(
                select(DBRun.id).where(DBRun.parent_run_id.in_(frontier), DBRun.project_id == row.project_id)
            )).scalars().all()
            frontier = [k for k in kids if k not in wanted]
            wanted.update(frontier)
    running = (await db.execute(
        select(DBRun).where(DBRun.id.in_(wanted), DBRun.project_id == row.project_id, DBRun.status == "running")
    )).scalars().all()
    reason = f"budget_exhausted: {', '.join(dims)}"
    for run in running:
        run.status, run.stop_reason = "stopped", reason
        run.completed_at = run.updated_at = utcnow_naive()
        await _emit_event(db, run.project_id, "run", {"action": "stopped", "run_id": run.id, "reason": reason})
    return [run.id for run in running]

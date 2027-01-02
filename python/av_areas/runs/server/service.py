"""Part of the registry server: runs."""


from sqlalchemy.ext.asyncio import AsyncSession
from av_server.models import DBRun
from av_server.services.trees import _summarize_tree_diff  # noqa: F401
from typing import Optional
from sqlalchemy import select


def _run_to_dict(r: DBRun) -> dict:
    return {
        "id": r.id, "project_id": r.project_id, "name": r.name, "status": r.status,
        "kind": r.kind, "improver_id": r.improver_id,
        "parent_run_id": r.parent_run_id, "created_by": r.created_by,
        "code_pointer": r.code_pointer, "env_snapshot_id": r.env_snapshot_id,
        "avh_object_id": r.avh_object_id,
        "policy_outcome": r.policy_outcome,
        "integrity_signals": r.integrity_signals,
        "plan_id": r.plan_id, "budget_id": r.budget_id, "stop_reason": r.stop_reason,
        "metrics_summary": r.metrics_summary or {},
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


async def _fetch_run(db: AsyncSession, run_id: str) -> Optional[DBRun]:
    return (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()

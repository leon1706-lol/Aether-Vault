"""Legal hold: nothing may remove the data of a held project. Every path that deletes asks here.

Commits, refs, runs and events of a held project stay, and so do its files, because garbage collection keeps what
any commit refers to. Audit records name no project reliably, so none of a held workspace's records are removed.
Setting and releasing a hold are routes of the governance area."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import or_, select, tuple_

from .audit import audit as _audit
from . import holds_rules
from .models import DBAuditLog, DBEvent, DBLegalHold


async def held_projects(db, tenant_id: str) -> set[str]:
    return set((await db.execute(select(DBLegalHold.project_id).where(
        DBLegalHold.tenant_id == tenant_id, DBLegalHold.released_at.is_(None)))).scalars())


async def held_pairs(db) -> set[tuple[str, str]]:
    """Every (workspace, project) under hold; for jobs that run across workspaces."""
    rows = await db.execute(select(DBLegalHold.tenant_id, DBLegalHold.project_id).where(
        DBLegalHold.released_at.is_(None)))
    return {(tenant, project) for tenant, project in rows.all()}


async def tenant_is_held(db, tenant_id: str) -> bool:
    return not holds_rules.may_remove(await held_projects(db, tenant_id), None)


def removable_events(pairs: set[tuple[str, str]]) -> tuple:
    """Conditions for a bulk delete of events that leaves held projects alone."""
    if not pairs:
        return ()
    return (or_(DBEvent.project_id.is_(None), tuple_(DBEvent.tenant_id, DBEvent.project_id).not_in(list(pairs))),)


def removable_audit(pairs: set[tuple[str, str]]) -> tuple:
    if not pairs:
        return ()
    return (DBAuditLog.tenant_id.not_in(sorted({tenant for tenant, _ in pairs})),)


async def refuse_if_held(db, tenant_id: str, project_id: str | None, action: str, who: str) -> None:
    """Call before anything is changed: the refusal is recorded and committed, then raised."""
    if holds_rules.may_remove(await held_projects(db, tenant_id), project_id):
        return
    _audit(db, who, "hold.refused", tenant_id, {"action": action}, 403, project_id=project_id)
    await db.commit()
    raise HTTPException(status_code=403, detail={"error": "policy_denied", "reason": "legal hold"})

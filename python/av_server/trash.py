"""What is in the trash stays hidden, and what is due is purged.

A purge removes only the commits nothing else refers to; garbage collection then frees their files. Deleting,
listing and restoring are routes of the governance area."""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, select

from .audit import audit as _audit
from . import holds, holds_rules
from .models import DBCommit, DBProject, DBRef, DBRunCommit, DBTrashItem, utcnow_naive

DEFAULT_TRASH_DAYS = 30
_BATCH = 500


def refuse(what: str) -> HTTPException:
    """403, not 409: the client reads 409 on a commit as "already stored"."""
    return HTTPException(status_code=403, detail={"error": "in_trash", "what": what})


async def project_is_trashed(db, project_id: str | None) -> bool:
    if not project_id:
        return False
    return (await db.execute(select(DBProject.deleted_at).where(DBProject.id == project_id))).scalar_one_or_none() \
        is not None


def trashed_projects():
    """For `where(column.not_in(...))` in list queries."""
    return select(DBProject.id).where(DBProject.deleted_at.is_not(None))


def _parents(parent_hash: str | None, extra: str | None) -> list[str]:
    found = [parent_hash] if parent_hash else []
    if extra:
        found += json.loads(extra)
    return found


def _reachable(tips: list[str], parents: dict[str, list[str]]) -> set[str]:
    seen, stack = set(), list(tips)
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(parents.get(current, []))
    return seen


async def purge(db, row: DBTrashItem, now: datetime | None = None) -> int:
    """Removes what only this project or branch used. Returns the number of commits deleted."""
    project_id, ref_names = row.payload["project_id"], row.payload["refs"]
    whole_project = row.kind == "project"
    if whole_project:
        ref_names = list((await db.execute(select(DBRef.name).where(
            DBRef.name.startswith(f"{project_id}/", autoescape=True)))).scalars())
    parents = {h: _parents(p, extra) for h, p, extra in (await db.execute(
        select(DBCommit.hash, DBCommit.parent_hash, DBCommit.extra_parents)
        .where(DBCommit.tenant_id == row.tenant_id))).all()}
    if whole_project:
        candidates = set((await db.execute(select(DBCommit.hash).where(
            DBCommit.tenant_id == row.tenant_id, DBCommit.project_id == project_id))).scalars())
    else:
        tips = list((await db.execute(select(DBRef.commit_hash).where(DBRef.name.in_(ref_names)))).scalars())
        candidates = _reachable(tips, parents) & set(parents)
    await db.execute(delete(DBRef).where(DBRef.name.in_(ref_names)))

    kept_tips = list((await db.execute(select(DBRef.commit_hash).where(DBRef.tenant_id == row.tenant_id))).scalars())
    if not whole_project:
        # A run's commits are its record; only deleting the whole project removes them.
        kept_tips += list((await db.execute(select(DBRunCommit.commit_hash).where(
            DBRunCommit.tenant_id == row.tenant_id))).scalars())
        # Commits of this project that no branch ever pointed to are not this branch's to delete.
    doomed = sorted(candidates - _reachable(kept_tips, parents))
    for start in range(0, len(doomed), _BATCH):
        batch = doomed[start:start + _BATCH]
        await db.execute(delete(DBRunCommit).where(DBRunCommit.commit_hash.in_(batch)))
        await db.execute(delete(DBCommit).where(DBCommit.hash.in_(batch)))
    if whole_project:
        await db.execute(delete(DBProject).where(DBProject.id == project_id))  # nothing left to hide
    row.purged_at = now or utcnow_naive()
    _audit(db, "server", "trash.purged", row.tenant_id,
           {"trash_id": row.id, "kind": row.kind, "commits": len(doomed)})
    return len(doomed)


async def purge_due(db, now: datetime) -> int:
    """Daily job; `db` must be a bypass session."""
    rows = (await db.execute(select(DBTrashItem).where(
        DBTrashItem.purge_at <= now, DBTrashItem.restored_at.is_(None), DBTrashItem.purged_at.is_(None))
        .with_for_update(skip_locked=True))).scalars().all()
    held = await holds.held_pairs(db)
    due = [row for row in rows if holds_rules.may_remove(
        {project for tenant, project in held if tenant == row.tenant_id}, row.payload["project_id"])]
    for row in due:
        await purge(db, row, now)
    return len(due)

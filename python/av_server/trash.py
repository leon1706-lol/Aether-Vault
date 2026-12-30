"""Deleting projects and branches: hidden at once, restorable for 30 days (Enterprise 180), then purged.

A purge removes only the commits nothing else refers to; garbage collection then frees their files."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select, update

from . import authz, holds, holds_rules, plan_state, pricing
from .database import get_session
from .models import (DBAuditLog, DBCommit, DBProject, DBProjectFreeze, DBRef, DBRunCommit, DBTrashItem,
                     DEFAULT_TENANT_ID, utcnow_naive)

router = APIRouter()
DEFAULT_BRANCH = "main"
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


def _caller(request: Request) -> tuple[str, str]:
    principal = getattr(request.state, "principal", None)
    return (principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID,
            principal.username if principal and principal.username else "anonymous")


def _require(request: Request, scope: str) -> None:
    if not authz.has_scope(getattr(request.state, "scopes", None), scope):
        raise HTTPException(status_code=403, detail=f"scope_denied: {scope} is required")


def _audit(db, username: str, action: str, tenant_id: str, details: dict) -> None:
    db.add(DBAuditLog(username=username, action=action, details=details, status_code=200, tenant_id=tenant_id,
                      ts=utcnow_naive()))


async def _purge_at(db, tenant_id: str, now: datetime) -> datetime:
    state = await plan_state.compute(db, tenant_id)
    days = pricing.load_catalog()["plans"][state.plan]["trash_days"] if state else 0
    return now + timedelta(days=days or DEFAULT_TRASH_DAYS)


async def _project_name(db, tenant_id: str, project_id: str) -> str | None:
    """The display name of a project this workspace has pushed to; None when there is none."""
    name = (await db.execute(select(DBCommit.project_name).where(
        DBCommit.project_id == project_id, DBCommit.tenant_id == tenant_id)
        .order_by(DBCommit.timestamp.desc()).limit(1))).scalar_one_or_none()
    if name is not None:
        return name
    return (await db.execute(select(DBProject.name).where(
        DBProject.id == project_id, DBProject.tenant_id == tenant_id))).scalar_one_or_none()


async def _refuse_frozen(db, project_id: str) -> None:
    if (await db.execute(select(DBProjectFreeze.frozen).where(
            DBProjectFreeze.project_id == project_id))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail={"error": "frozen", "what": project_id})


def _out(row: DBTrashItem) -> dict:
    return {"id": row.id, "kind": row.kind, "name": row.name, "deleted_by": row.deleted_by,
            "deleted_at": row.deleted_at.isoformat(), "purge_at": row.purge_at.isoformat()}


@router.delete("/api/projects/{project_id}")
async def delete_project(project_id: str, request: Request, db=Depends(get_session)):
    _require(request, "admin")
    tenant_id, who = _caller(request)
    name = await _project_name(db, tenant_id, project_id)
    if name is None:
        raise HTTPException(status_code=404, detail="Project not found")
    await _refuse_frozen(db, project_id)
    await holds.refuse_if_held(db, tenant_id, project_id, "project.delete", who)
    now = utcnow_naive()
    project = await db.get(DBProject, project_id)
    if project is None:
        project = DBProject(id=project_id, tenant_id=tenant_id, name=name, created_at=now)
        db.add(project)
    if project.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Project not found")
    live = list((await db.execute(select(DBRef.name).where(
        DBRef.name.startswith(f"{project_id}/", autoescape=True), DBRef.deleted_at.is_(None)))).scalars())
    await db.execute(update(DBRef).where(DBRef.name.in_(live)).values(deleted_at=now))
    project.deleted_at = now
    row = DBTrashItem(tenant_id=tenant_id, kind="project", name=name, deleted_by=who, deleted_at=now,
                      purge_at=await _purge_at(db, tenant_id, now), payload={"project_id": project_id, "refs": live})
    db.add(row)
    await db.flush()
    _audit(db, who, "project.delete", tenant_id, {"project_id": project_id, "trash_id": row.id})
    await db.commit()
    return _out(row)


@router.delete("/api/projects/{project_id}/branches/{branch:path}")
async def delete_branch(project_id: str, branch: str, request: Request, db=Depends(get_session)):
    _require(request, "policy:write")
    tenant_id, who = _caller(request)
    if branch == DEFAULT_BRANCH:
        raise HTTPException(status_code=409, detail={"error": "protected_branch", "what": branch})
    ref = (await db.execute(select(DBRef).where(
        DBRef.name == f"{project_id}/{branch}", DBRef.tenant_id == tenant_id, DBRef.deleted_at.is_(None))
        .with_for_update())).scalar_one_or_none()
    if ref is None or (ref.kind or "branch") != "branch":
        raise HTTPException(status_code=404, detail="Branch not found")
    await _refuse_frozen(db, project_id)
    await holds.refuse_if_held(db, tenant_id, project_id, "branch.delete", who)
    now = utcnow_naive()
    ref.deleted_at = now
    row = DBTrashItem(tenant_id=tenant_id, kind="branch", name=branch, deleted_by=who, deleted_at=now,
                      purge_at=await _purge_at(db, tenant_id, now),
                      payload={"project_id": project_id, "refs": [ref.name]})
    db.add(row)
    await db.flush()
    _audit(db, who, "branch.delete", tenant_id, {"project_id": project_id, "branch": branch, "trash_id": row.id})
    await db.commit()
    return _out(row)


async def _open_items(db, tenant_id: str) -> list[DBTrashItem]:
    return list((await db.execute(select(DBTrashItem).where(
        DBTrashItem.tenant_id == tenant_id, DBTrashItem.restored_at.is_(None), DBTrashItem.purged_at.is_(None))
        .order_by(DBTrashItem.deleted_at.desc()))).scalars())


async def _item(db, tenant_id: str, trash_id: str) -> DBTrashItem:
    row = (await db.execute(select(DBTrashItem).where(
        DBTrashItem.id == trash_id, DBTrashItem.tenant_id == tenant_id, DBTrashItem.restored_at.is_(None),
        DBTrashItem.purged_at.is_(None)).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Not in the trash")
    return row


@router.get("/api/trash")
async def list_trash(request: Request, db=Depends(get_session)):
    tenant_id, _ = _caller(request)
    return [_out(row) for row in await _open_items(db, tenant_id)]


@router.post("/api/trash/empty")
async def empty_trash(request: Request, db=Depends(get_session)):
    _require(request, "admin")
    tenant_id, who = _caller(request)
    purged = 0
    items = await _open_items(db, tenant_id)
    for row in items:
        await holds.refuse_if_held(db, tenant_id, row.payload["project_id"], "trash.empty", who)
    for row in items:
        await purge(db, row)
        purged += 1
    _audit(db, who, "trash.empty", tenant_id, {"purged": purged})
    await db.commit()
    return {"purged": purged}


@router.post("/api/trash/{trash_id}/restore")
async def restore(trash_id: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _caller(request)
    row = await _item(db, tenant_id, trash_id)
    _require(request, "admin" if row.kind == "project" else "policy:write")
    project_id = row.payload["project_id"]
    if row.kind == "project":
        await db.execute(update(DBProject).where(DBProject.id == project_id).values(deleted_at=None))
    elif await project_is_trashed(db, project_id):
        raise HTTPException(status_code=409, detail={"error": "restore_the_project_first", "what": project_id})
    await db.execute(update(DBRef).where(DBRef.name.in_(row.payload["refs"])).values(deleted_at=None))
    row.restored_at = utcnow_naive()
    _audit(db, who, "trash.restore", tenant_id, {"trash_id": row.id, "kind": row.kind})
    await db.commit()
    return _out(row)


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

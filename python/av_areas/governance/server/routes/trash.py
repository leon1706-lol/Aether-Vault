"""Deleting projects and branches: hidden at once, restorable for 30 days (Enterprise 180), then purged."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, update

from av_core import pricing
from av_server import holds, plan_state
from av_server.audit import audit as _audit
from av_server.callers import require as _require
from av_server.callers import tenant_and_name as _caller
from av_server.database import get_session
from av_server.models import DBCommit, DBProject, DBProjectFreeze, DBRef, DBTrashItem, utcnow_naive
from av_server.trash import DEFAULT_TRASH_DAYS, project_is_trashed, purge

router = APIRouter()
DEFAULT_BRANCH = "main"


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

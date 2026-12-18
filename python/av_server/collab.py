"""Comments on commits, runs and promotions, mentions, and the activity feed. Bodies are stored as typed and shown as
plain text by every client."""
from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select, update

from . import plan_state
from .database import get_session
from .models import (DBAuditLog, DBComment, DBCommit, DBEvent, DBMention, DBRun, DBUser, DEFAULT_TENANT_ID,
                     utcnow_naive)

router = APIRouter()
KINDS = ("commit", "run", "promotion")
MAX_BODY = 5000
_MENTION = re.compile(r"(?<![\w@.])@([A-Za-z0-9][A-Za-z0-9._-]{0,39})")


def _caller(request: Request):
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    return principal, tenant_id, who


async def _feature(db, request: Request, feature: str) -> None:
    principal, tenant_id, _ = _caller(request)
    await plan_state.require_feature(db, tenant_id, feature, principal.platform_role if principal else None)


def _visible(request: Request, project_id: str | None) -> bool:
    principal, _, _ = _caller(request)
    return not (principal and principal.project_restricted) or project_id in principal.project_grants


def _audit(db, who: str, action: str, tenant_id: str, details: dict | None = None, status_code: int = 200) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=status_code, tenant_id=tenant_id,
                      ts=utcnow_naive()))


def _out(row: DBComment) -> dict:
    return {"id": row.id, "project_id": row.project_id, "target_kind": row.target_kind, "target_id": row.target_id,
            "author": row.author, "body": row.body, "created_at": row.created_at.isoformat(),
            "resolved": row.resolved_at is not None, "resolved_by": row.resolved_by}


async def _target(db, tenant_id: str, kind: str, target_id: str) -> tuple[str, str]:
    """(project_id, full id) of what is commented on."""
    if kind == "commit":
        if not re.fullmatch(r"[0-9a-f]{4,64}", target_id):
            raise HTTPException(status_code=422, detail="target_id must be a commit hash")
        rows = (await db.execute(select(DBCommit.project_id, DBCommit.hash).where(
            DBCommit.tenant_id == tenant_id, DBCommit.hash.startswith(target_id)).limit(2))).all()
    elif kind == "run":
        rows = (await db.execute(select(DBRun.project_id, DBRun.id).where(
            DBRun.tenant_id == tenant_id, DBRun.id == target_id))).all()
    else:
        if not target_id.isdigit():
            raise HTTPException(status_code=422, detail="target_id must be the promotion's event id")
        rows = (await db.execute(select(DBEvent.project_id, DBEvent.id).where(
            DBEvent.tenant_id == tenant_id, DBEvent.id == int(target_id), DBEvent.kind.like("%promotion%")))).all()
    if len(rows) > 1:
        raise HTTPException(status_code=422, detail="the hash is ambiguous; give more of it")
    if not rows:
        raise HTTPException(status_code=404, detail="Nothing to comment on there")
    return rows[0][0], str(rows[0][1])


@router.post("/api/comments")
async def add_comment(request: Request, body: dict = Body(...), db=Depends(get_session)):
    await _feature(db, request, "comments")
    _, tenant_id, who = _caller(request)
    kind, text = body.get("target_kind"), body.get("body")
    if kind not in KINDS:
        raise HTTPException(status_code=422, detail=f"target_kind must be one of {', '.join(KINDS)}")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_BODY:
        raise HTTPException(status_code=422, detail=f"body must be 1 to {MAX_BODY} characters")
    project_id, target_id = await _target(db, tenant_id, kind, str(body.get("target_id") or ""))
    if not _visible(request, project_id):
        raise HTTPException(status_code=404, detail="Nothing to comment on there")
    row = DBComment(tenant_id=tenant_id, project_id=project_id, target_kind=kind, target_id=target_id, author=who,
                    body=text)
    db.add(row)
    await db.flush()
    names = set(_MENTION.findall(text))
    if names:
        known = (await db.execute(select(DBUser.username).where(
            DBUser.tenant_id == tenant_id, DBUser.username.in_(names), DBUser.deleted_at.is_(None)))).scalars()
        for name in set(known) - {who}:
            db.add(DBMention(tenant_id=tenant_id, comment_id=row.id, username=name))
    _audit(db, who, "comment.add", tenant_id, {"comment_id": row.id, "target": f"{kind}:{target_id}"}, status_code=201)
    await db.commit()
    return _out(row)


@router.get("/api/comments")
async def list_comments(request: Request, project_id: str | None = None, target_kind: str | None = None,
                        target_id: str | None = None, include_resolved: bool = False,
                        limit: int = Query(200, ge=1, le=1000), db=Depends(get_session)):
    await _feature(db, request, "comments")
    _, tenant_id, _ = _caller(request)
    query = select(DBComment).where(DBComment.tenant_id == tenant_id)
    if project_id:
        query = query.where(DBComment.project_id == project_id)
    if target_kind:
        query = query.where(DBComment.target_kind == target_kind)
    if target_id:
        query = query.where(DBComment.target_id.startswith(target_id, autoescape=True))
    if not include_resolved:
        query = query.where(DBComment.resolved_at.is_(None))
    rows = (await db.execute(query.order_by(DBComment.created_at, DBComment.id).limit(limit))).scalars().all()
    return [_out(row) for row in rows if _visible(request, row.project_id)]


@router.post("/api/comments/{comment_id}/resolve")
async def resolve_comment(comment_id: str, request: Request, db=Depends(get_session)):
    await _feature(db, request, "comments")
    _, tenant_id, who = _caller(request)
    row = await db.get(DBComment, comment_id)
    if row is None or row.tenant_id != tenant_id or not _visible(request, row.project_id):
        raise HTTPException(status_code=404, detail="Comment not found")
    row.resolved_at, row.resolved_by = utcnow_naive(), who
    _audit(db, who, "comment.resolve", tenant_id, {"comment_id": row.id})
    await db.commit()
    return _out(row)


@router.get("/api/mentions")
async def mentions(request: Request, db=Depends(get_session)):
    """Comments that mention the caller and were not marked as seen."""
    _, tenant_id, who = _caller(request)
    rows = (await db.execute(select(DBComment).join(DBMention, DBMention.comment_id == DBComment.id).where(
        DBMention.tenant_id == tenant_id, DBMention.username == who, DBMention.seen_at.is_(None))
        .order_by(DBComment.created_at.desc()).limit(100))).scalars().all()
    return [_out(row) for row in rows if _visible(request, row.project_id)]


@router.post("/api/mentions/seen")
async def mentions_seen(request: Request, db=Depends(get_session)):
    _, tenant_id, who = _caller(request)
    done = await db.execute(update(DBMention).where(
        DBMention.tenant_id == tenant_id, DBMention.username == who, DBMention.seen_at.is_(None))
        .values(seen_at=utcnow_naive()))
    _audit(db, who, "mention.seen", tenant_id)
    await db.commit()
    return {"seen": done.rowcount}


@router.get("/api/activity")
async def activity(request: Request, project_id: str | None = None, limit: int = Query(50, ge=1, le=500),
                   db=Depends(get_session)):
    """Newest first: what happened (events) and what was said (comments)."""
    await _feature(db, request, "activity_feed")
    _, tenant_id, _ = _caller(request)
    events = select(DBEvent).where(DBEvent.tenant_id == tenant_id)
    comments = select(DBComment).where(DBComment.tenant_id == tenant_id)
    if project_id:
        events = events.where(DBEvent.project_id == project_id)
        comments = comments.where(DBComment.project_id == project_id)
    items = [{"ts": e.ts.isoformat(), "kind": e.kind, "project_id": e.project_id, "detail": e.payload}
             for e in (await db.execute(events.order_by(DBEvent.id.desc()).limit(limit))).scalars()
             if _visible(request, e.project_id)]
    items += [{"ts": c.created_at.isoformat(), "kind": "comment", "project_id": c.project_id, "detail": _out(c)}
              for c in (await db.execute(comments.order_by(DBComment.created_at.desc()).limit(limit))).scalars()
              if _visible(request, c.project_id)]
    return sorted(items, key=lambda item: item["ts"], reverse=True)[:limit]

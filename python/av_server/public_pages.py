"""An opt-in public page and badge for one model: its lineage and metrics, never files, names or messages.

Off unless this is the cloud and it is live (AV_PUBLIC_PAGES=1)."""
from __future__ import annotations

import html
import os
import secrets

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy import select

from . import access, authz, edition, plan_state
from .database import get_session, system_session_factory
from .models import DBAuditLog, DBCommit, DBProject, DBPublicPage, DBRef, DEFAULT_TENANT_ID, utcnow_naive

router = APIRouter()
SHOWN = 100
_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "Cache-Control": "max-age=60",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def enabled() -> bool:
    return edition.is_cloud() and os.environ.get("AV_PUBLIC_PAGES") == "1"


def _audit(db, who: str | None, action: str, tenant_id: str, details: dict) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=200, tenant_id=tenant_id,
                      ts=utcnow_naive()))


async def _name(db, tenant_id: str, project_id: str) -> str | None:
    """The project's display name, or None when it has no commits or is in the trash."""
    row = (await db.execute(select(DBProject.deleted_at).where(
        DBProject.tenant_id == tenant_id, DBProject.id == project_id))).first()
    if row is not None and row.deleted_at is not None:
        return None
    return (await db.execute(select(DBCommit.project_name).where(
        DBCommit.tenant_id == tenant_id, DBCommit.project_id == project_id)
        .order_by(DBCommit.timestamp.desc()).limit(1))).scalar_one_or_none()


async def _page(db, slug: str) -> DBPublicPage:
    page = None
    if enabled():
        page = (await db.execute(select(DBPublicPage).where(
            DBPublicPage.slug == slug, DBPublicPage.withdrawn_at.is_(None)))).scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="No such page")
    return page


async def _content(slug: str) -> dict:
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        page = await _page(db, slug)
        name = await _name(db, page.tenant_id, page.project_id)
        if name is None:
            raise HTTPException(status_code=404, detail="No such page")
        current = (await db.execute(select(DBRef.commit_hash).where(
            DBRef.tenant_id == page.tenant_id, DBRef.name == f"{page.project_id}/main",
            DBRef.deleted_at.is_(None)))).scalar_one_or_none()
        lineage, seen = [], set()
        while current and current not in seen and len(lineage) < SHOWN:
            seen.add(current)
            commit = (await db.execute(select(DBCommit).where(
                DBCommit.tenant_id == page.tenant_id, DBCommit.hash == current))).scalar_one_or_none()
            if commit is None:
                break
            numbers = {k: v for k, v in (commit.metrics or {}).items()
                       if isinstance(v, (int, float)) and not isinstance(v, bool)}
            lineage.append({"commit": commit.hash[:12], "date": commit.timestamp.date().isoformat(),
                            "metrics": numbers, "parent": (commit.parent_hash or "")[:12] or None})
            current = commit.parent_hash
        return {"model": name, "lineage": lineage}


@router.get("/api/public/{slug}")
async def show(slug: str, format: str = "html"):
    content = await _content(slug)
    if format == "json":
        return JSONResponse(content, headers=_HEADERS)
    e = html.escape
    rows = "".join(
        f"<tr><td><code>{e(c['commit'])}</code></td><td>{e(c['date'])}</td><td>"
        + ", ".join(f"{e(str(k))} {v:g}" for k, v in c["metrics"].items()) + "</td></tr>"
        for c in content["lineage"])
    page = (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>{e(content['model'])} - Aether-Vault</title>"
            "<style>body{font-family:system-ui;max-width:48rem;margin:2rem auto;padding:0 1rem}"
            "td,th{text-align:left;padding:.3rem .8rem .3rem 0}@media(prefers-color-scheme:dark)"
            "{body{background:#111;color:#eee}a{color:#9cf}}</style>"
            f"<h1>{e(content['model'])}</h1><p>Lineage and metrics published by the owner. No files are shared.</p>"
            f"<table><tr><th>Version</th><th>Date</th><th>Metrics</th></tr>{rows}</table>"
            f"<form method=post action='/api/public/{e(slug)}/report'><button>Report this page</button></form></html>")
    return HTMLResponse(page, headers={**_HEADERS, "Content-Security-Policy":
                                       _HEADERS["Content-Security-Policy"] + "; form-action 'self'"})


@router.get("/api/public/{slug}/badge.svg")
async def badge(slug: str, metric: str | None = None):
    content = await _content(slug)
    newest = content["lineage"][0]["metrics"] if content["lineage"] else {}
    if metric and metric in newest:
        label, value = metric, f"{newest[metric]:g}"
    else:
        label, value = "versions", str(len(content["lineage"]))
    left, right = 16 + 7 * len(label), 16 + 7 * len(value)
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{left + right}' height='20' role='img' "
           f"aria-label='{html.escape(label)}: {html.escape(value)}'><rect width='{left}' height='20' fill='#444'/>"
           f"<rect x='{left}' width='{right}' height='20' fill='#2563eb'/>"
           "<g fill='#fff' font-family='Verdana,sans-serif' font-size='11'>"
           f"<text x='8' y='14'>{html.escape(label)}</text><text x='{left + 8}' y='14'>{html.escape(value)}</text>"
           "</g></svg>")
    return Response(svg, media_type="image/svg+xml", headers=_HEADERS)


@router.post("/api/public/{slug}/report")
async def report(slug: str):
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        page = await _page(db, slug)
        page.reports = min(page.reports + 1, 100_000)
        if page.reports <= 5:  # enough to be seen; more would only fill the audit log
            _audit(db, None, "public_page.report", page.tenant_id, {"page_id": page.id})
        await db.commit()
    return HTMLResponse("<p>Thank you. An administrator will look at it.</p>", headers=_HEADERS)


# -- the owner's side ------------------------------------------------------------

async def _owner(db, request: Request) -> tuple[str, str]:
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise HTTPException(status_code=403, detail="scope_denied: admin is required")
    await plan_state.require_feature(db, tenant_id, "cloud_sync", principal.platform_role if principal else None)
    return tenant_id, who


def _out(page: DBPublicPage) -> dict:
    return {"id": page.id, "project_id": page.project_id, "path": f"/api/public/{page.slug}",
            "published": page.withdrawn_at is None, "reports": page.reports}


async def _of_project(db, tenant_id: str, project_id: str) -> DBPublicPage | None:
    return (await db.execute(select(DBPublicPage).where(
        DBPublicPage.tenant_id == tenant_id, DBPublicPage.project_id == project_id))).scalar_one_or_none()


@router.post("/api/public-pages")
async def publish(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = await _owner(db, request)
    if not enabled():
        raise HTTPException(status_code=409, detail="public pages open when the cloud goes live")
    project_id = str(body.get("project_id"))
    if await _name(db, tenant_id, project_id) is None:
        raise HTTPException(status_code=404, detail="No such project")
    page = await _of_project(db, tenant_id, project_id)
    if page is None:
        page = DBPublicPage(tenant_id=tenant_id, project_id=project_id, slug=secrets.token_urlsafe(12),
                            created_by=who)
        db.add(page)
    page.withdrawn_at = None
    await db.flush()
    _audit(db, who, "public_page.publish", tenant_id, {"page_id": page.id, "project_id": project_id})
    await db.commit()
    return _out(page)


@router.get("/api/public-pages")
async def list_pages(request: Request, db=Depends(get_session)):
    tenant_id, _ = await _owner(db, request)
    rows = (await db.execute(select(DBPublicPage).where(DBPublicPage.tenant_id == tenant_id))).scalars().all()
    return [_out(page) for page in rows]


@router.delete("/api/public-pages/{project_id}")
async def withdraw(project_id: str, request: Request, db=Depends(get_session)):
    tenant_id, who = await _owner(db, request)
    page = await _of_project(db, tenant_id, project_id)
    if page is None or page.withdrawn_at is not None:
        raise HTTPException(status_code=404, detail="This project has no public page")
    page.withdrawn_at = utcnow_naive()
    _audit(db, who, "public_page.withdraw", tenant_id, {"page_id": page.id})
    await db.commit()
    return _out(page)


# -- moderation ------------------------------------------------------------------

@router.get("/api/platform/public-pages", dependencies=[Depends(access.require_platform("developer"))])
async def reported():
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        rows = (await db.execute(select(DBPublicPage).where(DBPublicPage.reports > 0)
                                 .order_by(DBPublicPage.reports.desc()).limit(200))).scalars().all()
        return [{**_out(page), "tenant_id": page.tenant_id} for page in rows]


@router.delete("/api/platform/public-pages/{page_id}", dependencies=[Depends(access.require_platform("admin"))])
async def take_down(page_id: str, request: Request):
    principal = getattr(request.state, "principal", None)
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        page = await db.get(DBPublicPage, page_id)
        if page is None:
            raise HTTPException(status_code=404, detail="No such page")
        page.withdrawn_at = utcnow_naive()
        _audit(db, principal.username if principal else None, "public_page.take_down", page.tenant_id,
               {"page_id": page.id})
        await db.commit()
        return _out(page)



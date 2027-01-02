"""Part of the registry server: audit log."""
from av_server.services.settings import AUDIT_RETENTION_DAYS
from sqlalchemy.ext.asyncio import AsyncSession
from av_server.models import DBAuditLog, DEFAULT_TENANT_ID, utcnow_naive
from fastapi import Depends, HTTPException, Query, Request
from typing import Optional
from fastapi.responses import StreamingResponse
from av_server.audit import request_audit as _audit
from av_server.services.cursors import _decode_id_cursor, _encode_id_cursor, _parse_iso_dt
from av_server.services.auth import _effective_tenant_id, _identity, _principal, require_scope
from av_server import access, audit_signing, entitlements, gc_run, holds
from av_server.database import async_session_factory, get_session, get_system_session
from sqlalchemy import func, select
from datetime import timedelta
from fastapi import APIRouter


router = APIRouter()


def _apply_audit_filters(stmt, *, project_id, action, action_prefix, username,
                          status_code, outcome, since, until):
    """Shared WHERE-clause builder for the list and export endpoints — kept as one
    function so the two routes can never drift on what a given filter set matches."""
    if project_id:
        stmt = stmt.where(DBAuditLog.project_id == project_id)
    if action:
        stmt = stmt.where(DBAuditLog.action == action)
    if action_prefix:
        # Escape SQL LIKE wildcards in the user-supplied prefix itself, then append ours.
        escaped = action_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(DBAuditLog.action.like(f"{escaped}%", escape="\\"))
    if username:
        stmt = stmt.where(DBAuditLog.username == username)
    if status_code is not None:
        stmt = stmt.where(DBAuditLog.status_code == status_code)
    if outcome:
        if outcome not in ("ok", "error"):
            raise HTTPException(status_code=422, detail=f"Invalid outcome: {outcome!r} (want 'ok' or 'error')")
        if outcome == "ok":
            stmt = stmt.where(DBAuditLog.status_code.is_not(None), DBAuditLog.status_code < 400)
        else:
            stmt = stmt.where(DBAuditLog.status_code.is_not(None), DBAuditLog.status_code >= 400)
    if since:
        stmt = stmt.where(DBAuditLog.ts >= _parse_iso_dt(since, "since"))
    if until:
        stmt = stmt.where(DBAuditLog.ts <= _parse_iso_dt(until, "until"))
    return stmt


def _audit_row_dict(a: "DBAuditLog") -> dict:
    return {"id": a.id, "ts": a.ts.isoformat() if a.ts else None, "username": a.username,
            "action": a.action, "project_id": a.project_id, "details": a.details,
            "status_code": a.status_code,
            # Exported/listed alongside everything else so an offline `av audit verify
            # --export` has what it needs without a second round trip.
            "chain_hash": a.chain_hash, "signature": a.signature,
            **({"pruned_prev": a.pruned_prev} if a.pruned_prev else {})}


@router.get("/api/admin/audit", dependencies=[Depends(require_scope("admin"))])
async def get_audit_log(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: Optional[str] = None,
    project_id: Optional[str] = None,
    action: Optional[str] = None,
    action_prefix: Optional[str] = None,
    username: Optional[str] = None,
    status_code: Optional[int] = None,
    outcome: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Trust surface: recent mutating-call trail with outcome capture. Filters: action
    (exact), action_prefix (route family), project_id, username, status_code, outcome
    ("ok"/"error"), since/until (ISO-8601). Pagination: `offset` (legacy) OR `cursor`
    (stable under concurrent inserts, unlike offset-N which can skip/repeat rows) --
    passing both is a 422."""
    if cursor and offset:
        raise HTTPException(status_code=422, detail="Pass either `cursor` or `offset`, not both.")
    stmt = _apply_audit_filters(
        select(DBAuditLog), project_id=project_id, action=action, action_prefix=action_prefix,
        username=username, status_code=status_code, outcome=outcome, since=since, until=until,
    )
    count_stmt = _apply_audit_filters(
        select(func.count()).select_from(DBAuditLog), project_id=project_id, action=action,
        action_prefix=action_prefix, username=username, status_code=status_code,
        outcome=outcome, since=since, until=until,
    )
    total = (await db.execute(count_stmt)).scalar_one()
    if cursor:
        stmt = stmt.where(DBAuditLog.id < _decode_id_cursor(cursor))
        rows = (await db.execute(stmt.order_by(DBAuditLog.id.desc()).limit(limit))).scalars().all()
    else:
        rows = (await db.execute(
            stmt.order_by(DBAuditLog.id.desc()).limit(limit).offset(offset)
        )).scalars().all()
    next_cursor = _encode_id_cursor(rows[-1].id) if len(rows) == limit else None
    return {"entries": [_audit_row_dict(a) for a in rows], "total": total,
            "limit": limit, "offset": offset, "next_cursor": next_cursor}


@router.get("/api/admin/audit/export", dependencies=[Depends(require_scope("admin"))])
async def export_audit_log(
    request: Request,
    format: str = Query("jsonl", pattern="^(jsonl|csv)$"),
    project_id: Optional[str] = None,
    action: Optional[str] = None,
    action_prefix: Optional[str] = None,
    username: Optional[str] = None,
    status_code: Optional[int] = None,
    outcome: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Streams the FILTERED set (same filters as the list endpoint, no pagination) as
    jsonl or csv for compliance export. Ordered oldest-first (unlike the list endpoint)
    so the file reads as a natural timeline top to bottom.

    V1.6.3: a real stream -- rows are fetched with `yield_per` and written to the
    response as they arrive, so a multi-year audit trail never exists as one string in
    the server process. The generator opens its OWN session: the request-scoped one can
    be torn down before a streamed body finishes, depending on the FastAPI version."""
    import csv
    import io
    import json as _json

    await entitlements.require_feature(db, _effective_tenant_id(request), "audit_export")
    stmt = _apply_audit_filters(
        select(DBAuditLog), project_id=project_id, action=action, action_prefix=action_prefix,
        username=username, status_code=status_code, outcome=outcome, since=since, until=until,
    ).order_by(DBAuditLog.id.asc()).execution_options(yield_per=500)
    tenant_id = db.info.get("tenant_id")
    fieldnames = ["id", "ts", "username", "action", "project_id", "details",
                  "status_code", "chain_hash", "signature", "pruned_prev"]

    async def _rows():
        async with async_session_factory() as session:
            session.info["tenant_id"] = tenant_id
            result = await session.stream(stmt)
            async for a in result.scalars():
                yield a

    async def _jsonl():
        async for a in _rows():
            yield _json.dumps(_audit_row_dict(a)) + "\n"

    async def _csv():
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        yield buf.getvalue()
        async for a in _rows():
            buf.seek(0)
            buf.truncate()
            d = _audit_row_dict(a)
            d["details"] = _json.dumps(d["details"]) if d["details"] is not None else ""
            writer.writerow(d)
            yield buf.getvalue()

    if format == "jsonl":
        body, media_type, filename = _jsonl(), "application/x-ndjson", "audit-export.jsonl"
    else:
        body, media_type, filename = _csv(), "text/csv", "audit-export.csv"

    return StreamingResponse(
        body, media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/api/admin/audit", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def prune_audit_log(request: Request, before_days: int = Query(AUDIT_RETENTION_DAYS, ge=0),
                          dry_run: bool = Query(False),
                          db: AsyncSession = Depends(get_system_session)):
    """Manual audit-trail pruning; the same window is swept automatically during GC.
    dry_run=true reports the count that WOULD be deleted without touching anything --
    no audit row is written for a dry run either."""
    cutoff = utcnow_naive() - timedelta(days=max(before_days, 0))
    removable = (DBAuditLog.ts < cutoff, *holds.removable_audit(await holds.held_pairs(db)))
    if dry_run:
        count = (await db.execute(select(func.count()).select_from(DBAuditLog).where(*removable))).scalar_one()
        return {"deleted": 0, "would_delete": count, "dry_run": True}
    await holds.refuse_if_held(db, _principal(request).tenant_id or DEFAULT_TENANT_ID, None, "audit.prune",
                               _identity(request) or "anonymous")
    deleted = await gc_run.prune_audit(db, *removable)
    await db.commit()
    _audit(db, _identity(request), "audit.prune", None,
           {"deleted": deleted, "before_days": before_days}, status_code=200)
    await db.commit()
    return {"deleted": deleted, "dry_run": False}


@router.get("/api/admin/audit/verify", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def verify_audit_chain(
    since_id: int = Query(0, ge=0),
    limit: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_session),
):
    """Walks the hash chain from `since_id` (exclusive) forward, recomputing each row's
    chain_hash and comparing against the stored value -- the FIRST mismatch is reported
    as a break. Also reports how many rows carry a signature and whether it verifies
    against this server's OWN public key -- a self-consistency check, not independent
    third-party verification (that's what `av audit verify` is for)."""
    from av_core.audit_chain import compute_chain_hash

    prev_hash = None
    if since_id:
        prev_row = (await db.execute(
            select(DBAuditLog.chain_hash).where(DBAuditLog.id == since_id)
        )).first()
        if prev_row is None:
            raise HTTPException(status_code=404, detail=f"no audit row with id {since_id}")
        prev_hash = prev_row[0]

    stmt = select(DBAuditLog).where(DBAuditLog.id > since_id).order_by(DBAuditLog.id.asc())
    if limit:
        stmt = stmt.limit(limit)
    # limit=0 means "the whole chain": walked as a server-side cursor (V1.6.3), never
    # materialized -- the chain check is strictly sequential anyway.
    result = await db.stream(stmt.execution_options(yield_per=500))

    signature_checks = {"verified": 0, "failed": 0, "absent": 0}
    pub_key = audit_signing.public_key_hex()
    checked = 0
    last_id = None
    try:
        async for row in result.scalars():
            last_id = row.id
            prev_hash = row.pruned_prev or prev_hash
            expected = compute_chain_hash(
                prev_hash, row.ts, row.username, row.action, row.project_id,
                row.status_code, row.details,
            )
            if expected != row.chain_hash:
                return {
                    "ok": False, "broken_at_id": row.id, "checked": checked,
                    "signature_checks": signature_checks,
                }
            if row.signature:
                if pub_key and audit_signing.verify(row.chain_hash, row.signature, pub_key):
                    signature_checks["verified"] += 1
                else:
                    signature_checks["failed"] += 1
            else:
                signature_checks["absent"] += 1
            prev_hash = row.chain_hash
            checked += 1
    finally:
        # The early return above would otherwise abandon the server-side cursor until the
        # session closes; release it (and its connection) deterministically.
        await result.close()

    return {
        "ok": True, "checked": checked,
        "last_id": last_id if last_id is not None else (since_id or None),
        "signature_checks": signature_checks,
    }


@router.get("/api/admin/audit/anchor", dependencies=[Depends(require_scope("admin"))])
async def audit_anchor(at_id: int = Query(0, ge=0), db: AsyncSession = Depends(get_session)):
    """The chain hash of audit row `at_id`, or of the newest row when omitted. An operator stores these outside the
    database (`av audit anchor`); any later rewrite of an anchored row changes its hash and no longer matches."""
    if at_id:
        row = (await db.execute(select(DBAuditLog.id, DBAuditLog.chain_hash).where(DBAuditLog.id == at_id))).first()
    else:
        row = (await db.execute(
            select(DBAuditLog.id, DBAuditLog.chain_hash).order_by(DBAuditLog.id.desc()).limit(1))).first()
    lowest = (await db.execute(select(func.min(DBAuditLog.id)))).scalar()
    return {"id": row[0] if row else None, "chain_hash": row[1] if row else None, "min_id": lowest}


@router.get("/api/admin/audit/public-key", dependencies=[Depends(require_scope("admin"))])
async def audit_signing_public_key():
    """The server's audit-signing public key, hex-encoded -- what an external verifier
    checks signatures against. 404 when AV_AUDIT_SIGNING_KEY_PATH isn't configured."""
    key = audit_signing.public_key_hex()
    if key is None:
        raise HTTPException(status_code=404, detail="audit signing is not configured on this server")
    return {"public_key": key}

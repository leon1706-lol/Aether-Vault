"""Part of the registry server: repository."""


import re
from av_server.services.settings import AUDIT_RETENTION_DAYS, GC_GRACE_SECONDS
from sqlalchemy.ext.asyncio import AsyncSession
from av_server.services.store import CAS_ISOLATION, _cas_tenant_id, storage
from av_server.models import DBCommit, DBObject, DBRef, DEFAULT_TENANT_ID, utcnow_naive
from fastapi import Depends, HTTPException, Query, Request
from av_server.services.events import EVENT_RETENTION_DAYS, _emit_event
from typing import List, Optional
from av_server.services.trees import RefUpdate, _full_parents, _payload_out, _signature_out, resolve_trees, validate_ref_name
from fastapi.responses import StreamingResponse
from av_server.database import TENANCY_ENFORCE, get_session, get_system_session
from av_server.audit import request_audit as _audit
from av_server.services.auth import _identity, _principal, require_scope
from av_server import access, gc_run, holds, org_rules, own_storage, trash
from av_server.redis_cache import cache
from sqlalchemy import func, select
from av_core import codec as objcodec
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# Refs
# ---------------------------------------------------------------------------

@router.put("/api/refs/{ref_name:path}")
async def update_ref(
    ref_name: str, payload: RefUpdate, request: Request,
    db: AsyncSession = Depends(get_session),
) -> dict:
    ref_name = validate_ref_name(ref_name)
    project_id = ref_name.split("/", 1)[0] if "/" in ref_name else None
    kind = payload.kind or "branch"
    if kind not in ("branch", "tag"):
        raise HTTPException(status_code=422, detail="kind must be 'branch' or 'tag'")
    if kind == "tag" and ref_name.split("/")[1:2] != ["tags"]:
        raise HTTPException(status_code=422, detail="tag refs are named <project_id>/tags/<name>")
    # SELECT ... FOR UPDATE serializes concurrent writers on this ref row; the
    # expected_hash check below is what makes that serialization meaningful.
    stmt = select(DBRef).where(DBRef.name == ref_name).with_for_update()
    result = await db.execute(stmt)
    ref = result.scalar_one_or_none()
    current_hash = ref.commit_hash if ref else None
    if (ref is not None and ref.deleted_at is not None) or await trash.project_is_trashed(db, project_id):
        raise trash.refuse(ref_name)
    if ref is not None and (ref.kind or "branch") != kind:
        raise HTTPException(status_code=409, detail={"error": "kind_conflict", "ref": ref_name,
                                                     "existing_kind": ref.kind or "branch"})
    if kind == "tag" and ref is not None and current_hash != payload.commit_hash and not payload.force:
        _audit(db, _identity(request), "ref.update", project_id,
               {"ref": ref_name, "commit_hash": payload.commit_hash, "current_hash": current_hash,
                "reason": "tag_exists"}, status_code=409)
        await db.commit()
        raise HTTPException(status_code=409, detail={"error": "tag_exists", "ref": ref_name,
                                                     "current": current_hash})
    if (payload.create and ref is not None) or (payload.expected_hash is not None and current_hash != payload.expected_hash):
        _audit(db, _identity(request), "ref.update", project_id,
               {"ref": ref_name, "commit_hash": payload.commit_hash,
                "expected_hash": payload.expected_hash, "current_hash": current_hash},
               status_code=409)
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail={"error": "ref_race", "ref": ref_name, "current": current_hash,
                    "expected": payload.expected_hash},
        )
    if kind == "tag" and ref is not None and project_id and current_hash != payload.commit_hash:
        await holds.refuse_if_held(db, ref.tenant_id, project_id, "tag.move", _identity(request) or "anonymous")
    if kind == "branch" and project_id:
        reason = await org_rules.refused_ref_update(db, _principal(request).tenant_id or DEFAULT_TENANT_ID,
                                                    ref_name.split("/", 1)[1], payload.commit_hash, current_hash)
        if reason:
            _audit(db, _identity(request), "ref.update", project_id,
                   {"ref": ref_name, "commit_hash": payload.commit_hash, "reason": reason}, status_code=403)
            await db.commit()
            raise HTTPException(status_code=403, detail={"error": "policy_denied", "reason": reason})
    if ref:
        ref.commit_hash = payload.commit_hash
        if kind == "tag":
            ref.meta = payload.meta
    else:
        db.add(DBRef(name=ref_name, commit_hash=payload.commit_hash, kind=kind,
                     meta=payload.meta if kind == "tag" else None))
    await _emit_event(db, project_id, "ref", {"ref": ref_name, "commit_hash": payload.commit_hash, "kind": kind})
    _audit(db, _identity(request), "ref.update", project_id,
           {"ref": ref_name, "commit_hash": payload.commit_hash, "kind": kind}, status_code=200)
    await db.commit()
    return {"status": "updated"}


@router.get("/api/refs/{ref_name:path}")
async def get_ref(
    ref_name: str, db: AsyncSession = Depends(get_session)
) -> dict:
    ref_name = validate_ref_name(ref_name)
    result = await db.execute(select(DBRef).where(DBRef.name == ref_name))
    ref = result.scalar_one_or_none()
    if ref is not None and ref.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Ref not found")
    if not ref:
        # Fallback to legacy file-based storage
        commit_hash = storage.get_ref(ref_name)
        if commit_hash:
            return {"ref": ref_name, "commit_hash": commit_hash}
        raise HTTPException(status_code=404, detail="Ref not found")
    return {"ref": ref.name, "commit_hash": ref.commit_hash, "kind": ref.kind or "branch", "meta": ref.meta}


@router.delete("/api/refs/{ref_name:path}", dependencies=[Depends(require_scope("policy:write"))])
async def delete_ref(ref_name: str, request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    """Deletes a TAG ref. Branches are never deleted here: their history is the registry's record."""
    ref_name = validate_ref_name(ref_name)
    project_id = ref_name.split("/", 1)[0] if "/" in ref_name else None
    ref = (await db.execute(select(DBRef).where(DBRef.name == ref_name).with_for_update())).scalar_one_or_none()
    if ref is None:
        raise HTTPException(status_code=404, detail="Ref not found")
    if (ref.kind or "branch") != "tag":
        raise HTTPException(status_code=422, detail="only tag refs can be deleted")
    await holds.refuse_if_held(db, ref.tenant_id, project_id, "ref.delete", _identity(request) or "anonymous")
    await db.delete(ref)
    await _emit_event(db, project_id, "ref", {"ref": ref_name, "deleted": True, "kind": "tag"})
    _audit(db, _identity(request), "ref.delete", project_id, {"ref": ref_name, "commit_hash": ref.commit_hash}, status_code=200)
    await db.commit()
    return {"status": "deleted"}


@router.get("/api/refs")
async def list_refs(project_id: Optional[str] = None, kind: str = Query("branch", pattern="^(branch|tag|all)$"),
                    limit: int = Query(1000, ge=1, le=5000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)) -> dict:
    # Refs are namespaced "<project_id>/<branch>" by the client rather than via a DB
    # column, since the ref-name path parameter already supports slashes.
    # V1.6.3: bounded (default 1000, ordered by name) -- the dashboard polls this every
    # 15 s and it used to return the whole table. The flat {name: hash} shape is
    # unchanged; a registry with more refs than `limit` pages with `offset`, or uses
    # /api/sync/refs which already carries a paging envelope.
    # `kind` defaults to "branch" so tags never show up where callers expect branches; tag
    # listings (kind=tag) return {name: commit_hash} too, with annotations via GET /api/refs/{name}.
    query = select(DBRef).where(DBRef.deleted_at.is_(None))
    if kind != "all":
        query = query.where(DBRef.kind == kind)
    if project_id:
        query = query.where(DBRef.name.like(f"{project_id}/%"))
    query = query.order_by(DBRef.name).limit(limit).offset(offset)
    result = await db.execute(query)
    refs = result.scalars().all()
    if refs:
        return {r.name: r.commit_hash for r in refs}
    if project_id or offset or kind == "tag":
        return {}
    # Fallback to legacy storage
    legacy = storage.list_refs()
    return dict(sorted(legacy.items())[offset:offset + limit])


# ---------------------------------------------------------------------------
# Stats (legacy endpoint preserved)
# ---------------------------------------------------------------------------

@router.get("/api/stats")
async def get_stats(db: AsyncSession = Depends(get_session)) -> dict:
    # Use indexed DB aggregates instead of walking the CAS objects directory (the Web UI
    # polls this every ~15s); fall back to the filesystem only when the DB has no objects yet.
    total_objects = (await db.execute(select(func.count(DBObject.hash)))).scalar_one()
    if total_objects == 0:
        return storage.get_storage_stats()

    total_size = (await db.execute(select(func.sum(DBObject.size)))).scalar_one() or 0
    total_commits = (await db.execute(select(func.count(DBCommit.hash)))).scalar_one()
    total_refs = (await db.execute(select(func.count(DBRef.name)))).scalar_one()
    return {
        "total_objects": total_objects,
        "total_commits": total_commits,
        "total_refs": total_refs,
        "total_size_bytes": total_size,
    }

# Delete in batches to stay well under driver bind-parameter limits (asyncpg ~32k).


@router.post("/api/admin/gc", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def run_garbage_collection(request: Request, db: AsyncSession = Depends(get_system_session)) -> dict:
    """
    Mark-and-sweep GC (see `gc_run.py`):
    1. Walk every commit's Merkle Tree to collect live hashes.
    2. Delete orphaned DBObject rows and physical shard files (respecting a grace period
       so concurrently-uploaded-but-not-yet-committed objects are not reaped).
    3. Delete DBTree rows for trees no longer referenced.
    4. Rebuild the Redis Bloom Filter from surviving hashes.
    """
    try:
        result = await gc_run.run_gc(db, storage, cache, grace_seconds=GC_GRACE_SECONDS, isolation=CAS_ISOLATION,
                                     event_days=EVENT_RETENTION_DAYS, audit_days=AUDIT_RETENTION_DAYS)
        summary = {key: result[key] for key in ("deleted_objects", "alive_objects", "reused_trees")}
        await _emit_event(db, None, "gc", summary)
        # v1.2.5: GC is destructive (permanently deletes objects/trees) and was the most
        # notable audit-coverage gap — closing it per the WP-2 coverage matrix.
        _audit(db, _identity(request), "admin.gc", None, summary, status_code=200)
        await db.commit()
        return result
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))

@router.get("/api/sync/refs")
async def sync_refs(limit: int = Query(1000, ge=1, le=5000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)):
    """Endpoint for remote teams to pull branch references with pagination."""
    result = await db.execute(select(DBRef).where(DBRef.deleted_at.is_(None))
                              .order_by(DBRef.name).limit(limit).offset(offset))
    refs = result.scalars().all()
    return {
        "timestamp": utcnow_naive().isoformat(),
        # Branches only under `refs` (the shape every client expects); tags ride beside it.
        "refs": {r.name: r.commit_hash for r in refs if (r.kind or "branch") == "branch"},
        "tags": {r.name: {"commit_hash": r.commit_hash, "meta": r.meta} for r in refs if r.kind == "tag"},
        "next_offset": offset + limit if len(refs) == limit else None
    }

BATCH_DOWNLOAD_MAX_OBJECTS = 512


@router.post("/api/sync/batch-download")
async def download_objects_batch(hashes: List[str], request: Request) -> StreamingResponse:
    """Many objects in one response: for each requested hash that exists, a frame of the 64-hex hash, an 8-byte
    big-endian length and the bytes. Hashes the server lacks are simply absent; the client asks again, one by one."""
    if len(hashes) > BATCH_DOWNLOAD_MAX_OBJECTS:
        raise HTTPException(status_code=400, detail=f"at most {BATCH_DOWNLOAD_MAX_OBJECTS} objects per request")
    if not all(re.fullmatch(r"[a-f0-9]{64}", h) for h in hashes):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    tenant = _cas_tenant_id(request)
    paths = [(h, storage.get_object_path(h, tenant)) for h in dict.fromkeys(hashes)]
    away = await own_storage.find_many(_principal(request).tenant_id or DEFAULT_TENANT_ID,
                                       [h for h, path in paths if not path])

    def frames():
        for h, path in paths:
            if not path:
                if h in away:
                    client, size = away[h]
                    yield h.encode("ascii") + size.to_bytes(8, "big")
                    yield from client.open(h)
                continue
            yield h.encode("ascii") + storage.raw_size(path).to_bytes(8, "big")
            yield from objcodec.iter_object(path)

    return StreamingResponse(frames(), media_type="application/x-av-object-stream")


@router.post("/api/sync/batch-objects")
async def check_objects_batch(hashes: List[str], request: Request, db: AsyncSession = Depends(get_session)):
    """Check existence of multiple objects at once for faster synchronization."""
    found = []
    definitely_missing = []
    might_exist = []
    cas_tenant_id = _cas_tenant_id(request)

    # V1.6.0 (Probleme.md): was one awaited BF.EXISTS round trip PER hash -- a real push's
    # object list paid that serially before ever reaching Postgres. check_hashes_exist()
    # batches via BF.MEXISTS (chunked internally), same fail-open semantics per hash.
    existence = await cache.check_hashes_exist(hashes, cas_tenant_id)
    for h in hashes:
        if existence.get(h, True):
            might_exist.append(h)
        else:
            definitely_missing.append(h)

    if might_exist:
        stmt = select(DBObject.hash).where(DBObject.hash.in_(might_exist))
        # Same shared-vs-isolated distinction as upload_object/head_object above --
        # shared mode's global batch existence check is deliberately unfiltered.
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        db_found = list(result.scalars().all())
    else:
        db_found = []
        
    for h in db_found:
        found.append(h)
        
    db_found_set = set(db_found)
    actually_missing = definitely_missing + [h for h in might_exist if h not in db_found_set]
    
    return {
        "found": found,
        "missing": actually_missing
    }


# ---------------------------------------------------------------------------
# Web UI Dashboard Endpoints
# ---------------------------------------------------------------------------

@router.get("/api/commits")
async def list_commits(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    project_id: Optional[str] = None,
    include_layers: bool = False,
    db: AsyncSession = Depends(get_session)
) -> dict:
    """Paginated commit list for the Web UI dashboard, newest first. Optionally scoped to
    a single project via ?project_id=. When TENANCY_ENFORCE is on, filtered explicitly to
    the caller's tenant here -- NOT left to RLS alone, since this repo's own default
    docker-compose.yml connects as a Postgres superuser, which unconditionally bypasses
    row-level security (verified live, not assumed).

    ?include_layers=true additionally resolves each returned commit's full tree in this
    single response, replacing WeightDiffPanel.tsx's old N-parallel-requests pattern.
    Trees are resolved sequentially (NOT via asyncio.gather) since get_session() hands
    out one AsyncSession per request backed by a single connection, and concurrent
    queries on it aren't safe.
    """
    query = select(DBCommit).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    count_query = select(func.count(DBCommit.hash)).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    if project_id:
        query = query.where(DBCommit.project_id == project_id)
        count_query = count_query.where(DBCommit.project_id == project_id)
    if TENANCY_ENFORCE:
        caller_tenant = _principal(request).tenant_id
        if caller_tenant is not None:
            query = query.where(DBCommit.tenant_id == caller_tenant)
            count_query = count_query.where(DBCommit.tenant_id == caller_tenant)

    result = await db.execute(query.order_by(DBCommit.timestamp.desc()).limit(limit).offset(offset))
    commits = result.scalars().all()
    total_result = await db.execute(count_query)
    total = total_result.scalar_one()

    commit_dicts = []
    for c in commits:
        d = {
            "hash": c.hash,
            "message": c.message,
            "author": c.author,
            "timestamp": c.timestamp.isoformat() if c.timestamp else None,
            "parent_hash": c.parent_hash,
            "parents": _full_parents(c.parent_hash, c.extra_parents),
            "root_tree_hash": c.root_tree_hash,
            "tags": c.tags or [],
            "metrics": c.metrics or {},
            "project_id": c.project_id,
            "project_name": c.project_name,
            "signature": _signature_out(c.signature),
            "env_snapshot_id": c.env_snapshot_id,
        }
        commit_dicts.append(d)

    if include_layers:
        # V1.6.0 (WS5.7): one shared multi-root resolution for the whole page instead of
        # one independent tree walk per commit -- see resolve_trees()'s own docstring.
        roots = [c.root_tree_hash for c in commits if c.root_tree_hash]
        trees_by_root = await resolve_trees(db, roots) if roots else {}
        for d, c in zip(commit_dicts, commits):
            d["tree"] = trees_by_root.get(c.root_tree_hash, {}) if c.root_tree_hash else {}
            d["payload"] = _payload_out(c.payload)

    return {
        "commits": commit_dicts,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if offset + limit < total else None,
    }


@router.get("/api/projects")
async def list_projects(request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    """Every project that has ever pushed a commit to this registry, for the Web UI's
    Projects tab. A full-table enumeration with no single `project_id`, so
    `_enforce_project_tenant` treats it as a legitimate no-op -- needs its own explicit
    tenant filter below.

    **NOT covered by RLS alone in this repo's own default deployment** -- verified live:
    Postgres unconditionally exempts SUPERUSERS from row-level security, and this repo's
    default `docker-compose.yml` connects as one. RLS still has real value as defense-in-
    depth for a deployment connecting as a genuinely non-superuser role. Some other
    unfiltered list routes (`GET /api/runs`, `GET /api/events`) are not yet fixed the same
    way -- a genuine fix (a dedicated non-superuser role) is an infrastructure change."""
    stmt = (
        select(
            DBCommit.project_id,
            DBCommit.project_name,
            func.count(DBCommit.hash).label("commit_count"),
            func.max(DBCommit.timestamp).label("last_push"),
        ).group_by(DBCommit.project_id, DBCommit.project_name)
        .order_by(func.max(DBCommit.timestamp).desc())
    ).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    if TENANCY_ENFORCE:
        principal = _principal(request)
        if principal.tenant_id is not None:
            stmt = stmt.where(DBCommit.tenant_id == principal.tenant_id)
    caller = _principal(request)
    if caller.project_restricted:
        stmt = stmt.where(DBCommit.project_id.in_(sorted(caller.project_grants)))
    result = await db.execute(stmt)
    return {
        "projects": [
            {
                "project_id": row.project_id,
                "project_name": row.project_name,
                "commit_count": row.commit_count,
                "last_push": row.last_push.isoformat() if row.last_push else None,
            }
            for row in result.all()
        ]
    }


@router.get("/api/dashboard/summary")
async def dashboard_summary(db: AsyncSession = Depends(get_session)) -> dict:
    """Unified summary endpoint for the Web UI dashboard home page."""
    # Commits
    commit_result = await db.execute(
        select(DBCommit).order_by(DBCommit.timestamp.desc()).limit(50)
    )
    commits = commit_result.scalars().all()

    total_commits_result = await db.execute(select(func.count(DBCommit.hash)))
    total_commits = total_commits_result.scalar_one()

    # Refs
    ref_result = await db.execute(select(DBRef).where(DBRef.deleted_at.is_(None)).order_by(DBRef.name).limit(1000))
    refs = ref_result.scalars().all()

    # Objects count and size
    total_objects_result = await db.execute(select(func.count(DBObject.hash)))
    total_objects = total_objects_result.scalar_one()
    
    total_size_result = await db.execute(select(func.sum(DBObject.size)))
    total_size = total_size_result.scalar_one() or 0

    return {
        "server_version": "1.4.0",
        "total_commits": total_commits,
        "total_branches": len(refs),
        "total_objects": total_objects,
        "total_size_bytes": total_size,
        "refs": {r.name: r.commit_hash for r in refs},
        "recent_commits": [
            {
                "hash": c.hash,
                "message": c.message,
                "author": c.author,
                "timestamp": c.timestamp.isoformat() if c.timestamp else None,
                "parent_hash": c.parent_hash,
                "root_tree_hash": c.root_tree_hash,
                "tags": c.tags or [],
                "metrics": c.metrics or {},
            }
            for c in commits[:20]
        ],
    }

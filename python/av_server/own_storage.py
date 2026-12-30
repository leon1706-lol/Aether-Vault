"""A workspace's own bucket: connecting it, reading and writing through it, and moving objects in verified batches."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError

from . import authz, backends, edition, holds, netguard, plan_state, usage
from .database import async_session_factory, get_session
from .models import (DBAuditLog, DBCommit, DBObject, DBObjectLocation, DBRef, DBStorageBackend, DBTenant, DBTree,
                     DEFAULT_TENANT_ID, utcnow_naive)
from .sso_crypto import VALUE_PREFIX, decrypt_value, encrypt_value

logger = logging.getLogger(__name__)


class ColdStorageRestoreStarted(backends.BackendError):
    """The object is in cold storage; a restore was started and the copy can be retried later."""


class HashMismatch(backends.BackendError):
    """A copy's bytes do not hash to the object id."""


def failure_reason(exc: Exception) -> str:
    """A fixed, safe reason for the response; the exception itself (provider messages, paths) goes to the log only."""
    logger.warning("object move failed", exc_info=exc)
    if isinstance(exc, ColdStorageRestoreStarted):
        return "it is in cold storage; a restore was started"
    if isinstance(exc, HashMismatch):
        return "a copy does not match its hash; nothing was removed"
    return "storage backend error" if isinstance(exc, backends.BackendError) else "i/o error"


router = APIRouter()
_SECRETS = {"s3": ("access_key_id", "secret_access_key"), "azure": ("connection_string",)}
_REQUIRED = {"s3": ("bucket",), "azure": ("container",)}
_OPTIONAL = {"s3": ("prefix", "region", "endpoint_url"), "azure": ("prefix",)}
BATCH = 50
RETRY_AFTER = 3600  # seconds; a standard restore takes a few hours
_clients: dict = {}


def client_of(row: DBStorageBackend):
    """The backend object of one saved connection, built once per process."""
    cached = _clients.get(row.id)
    if cached is None:
        config = {k: decrypt_value(v) if k in _SECRETS[row.kind] else v for k, v in row.config.items()}
        cached = _clients[row.id] = backends.remote(row.kind, config, row.tenant_id)
    return cached


async def active(db, tenant_id: str) -> DBStorageBackend | None:
    return (await db.execute(select(DBStorageBackend).where(
        DBStorageBackend.tenant_id == tenant_id, DBStorageBackend.active.is_(True)).limit(1))).scalar_one_or_none()


async def backend_of(db, tenant_id: str, sha256: str) -> DBStorageBackend | None:
    """The connection that holds this object, or None when it is on the registry's disk."""
    return (await db.execute(select(DBStorageBackend).join(
        DBObjectLocation, DBObjectLocation.backend_id == DBStorageBackend.id).where(
        DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.hash == sha256))).scalar_one_or_none()


async def put_upload(db, backend: DBStorageBackend, sha256: str, path: Path) -> None:
    """Sends an upload, already hash-checked on disk, to the workspace's bucket and records where it is."""
    client = client_of(backend)

    def send() -> None:
        client.put(sha256, path)
        if client.stat(sha256) != path.stat().st_size:
            raise backends.BackendError("the stored size does not match the upload")

    await asyncio.to_thread(send)
    # merge: a row left over from a failed cleanup may still be there
    await db.merge(DBObjectLocation(tenant_id=backend.tenant_id, hash=sha256, backend_id=backend.id))


async def _readable(db, location: DBObjectLocation, client) -> bool:
    """True when a cold object can be read now; otherwise its restore is started."""
    if not await asyncio.to_thread(client.restore, location.hash):
        location.restore_requested_at = location.restore_requested_at or utcnow_naive()
        await db.commit()
        return False
    location.restored_until = utcnow_naive() + timedelta(days=backends.RESTORE_DAYS)
    await db.commit()
    return True


async def find(tenant_id: str, sha256: str):
    """(client, size) for an object that is not on disk, or None. 503 while a cold object is being restored."""
    async with async_session_factory() as db:
        db.info["tenant_id"] = tenant_id
        row = await backend_of(db, tenant_id, sha256)
        if row is None:
            return None
        size = (await db.execute(select(DBObject.size).where(
            DBObject.tenant_id == tenant_id, DBObject.hash == sha256))).scalar_one_or_none()
        client = client_of(row)
        location = await db.get(DBObjectLocation, (tenant_id, sha256))
        if location.tier == "cold" and not await _readable(db, location, client):
            raise HTTPException(status_code=503, headers={"Retry-After": str(RETRY_AFTER)},
                                detail={"error": "restoring", "retry_after": RETRY_AFTER})
    if size is None:
        size = await asyncio.to_thread(client.stat, sha256)
    return None if size is None else (client, size)


async def find_many(tenant_id: str, hashes: list[str]) -> dict:
    """{hash: (client, size)} for those of `hashes` that are in a bucket."""
    if not hashes:
        return {}
    try:
        async with async_session_factory() as db:
            db.info["tenant_id"] = tenant_id
            rows = (await db.execute(select(DBStorageBackend, DBObject.hash, DBObject.size).join(
                DBObjectLocation, DBObjectLocation.backend_id == DBStorageBackend.id).join(
                DBObject, (DBObject.tenant_id == DBObjectLocation.tenant_id) & (DBObject.hash == DBObjectLocation.hash)
            ).where(DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.hash.in_(hashes),
                    DBObjectLocation.tier == "hot"))).all()  # cold ones are asked for one by one
            return {sha256: (client_of(row), size) for row, sha256, size in rows}
    except (OSError, SQLAlchemyError):
        return {}  # without the database the files on disk are still served


async def read_bytes(db, tenant_id: str, sha256: str) -> bytes | None:
    row = await backend_of(db, tenant_id, sha256)
    if row is None:
        return None
    client = client_of(row)
    try:
        return await asyncio.to_thread(lambda: b"".join(client.open(sha256)))
    except backends.BackendError:
        return None


def _range(header: str | None, size: int) -> tuple[int, int] | None:
    """(first, last) of a single `bytes=` range; None means the whole object. 416 when it cannot be met."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first == "":
        start, end = max(size - int(last), 0), size - 1
    else:
        start, end = int(first), min(int(last) if last else size - 1, size - 1)
    if start >= size or end < start:
        raise HTTPException(status_code=416, detail="range not satisfiable",
                            headers={"Content-Range": f"bytes */{size}"})
    return start, end


async def download(tenant_id: str, sha256: str, request: Request):
    found = await find(tenant_id, sha256)
    if found is None:
        return None
    client, size = found
    headers = {"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{sha256}"', "Accept-Ranges": "bytes"}
    wanted = _range(request.headers.get("range"), size)
    start, end = wanted or (0, size - 1)
    headers["Content-Length"] = str(end - start + 1)
    if wanted:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    stream = client.open(sha256, start, end - start + 1 if wanted else None)
    return StreamingResponse(stream, status_code=206 if wanted else 200, headers=headers,
                             media_type="application/octet-stream")


async def delete_orphans(db) -> None:
    """Garbage collection: removes bucket copies whose object row is gone. A failed delete leaves the location row,
    so the next collection tries again."""
    gone = ~select(DBObject.hash).where(
        DBObject.tenant_id == DBObjectLocation.tenant_id, DBObject.hash == DBObjectLocation.hash).exists()
    rows = (await db.execute(select(DBObjectLocation, DBStorageBackend).join(
        DBStorageBackend, DBStorageBackend.id == DBObjectLocation.backend_id).where(gone))).all()
    for location, backend in rows:
        try:
            await asyncio.to_thread(client_of(backend).delete, location.hash)
        except backends.BackendError:
            continue
        await db.delete(location)


async def recount(db, tenant_id: str) -> None:
    """The customer's own bucket does not count against the plan's storage."""
    total = (await db.execute(select(func.coalesce(func.sum(DBObject.size), 0)).where(
        DBObject.tenant_id == tenant_id,
        ~select(DBObjectLocation.hash).where(
            DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.hash == DBObject.hash,
            DBObjectLocation.backend_id.is_not(None)).exists()))).scalar()
    await usage.set_bytes(db, tenant_id, int(total))


# -- routes ----------------------------------------------------------------------

def _audit(db, who: str, action: str, tenant_id: str, details: dict | None = None) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=200, tenant_id=tenant_id,
                      ts=utcnow_naive()))


async def _admin(db, request: Request) -> tuple[str, str]:
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise HTTPException(status_code=403, detail="scope_denied: admin is required")
    await plan_state.require_feature(db, tenant_id, "own_storage", principal.platform_role if principal else None)
    return tenant_id, who


async def _isolated_enough(db) -> None:
    """With shared storage one tenant's upload stands for all; a private bucket would then break the others."""
    if os.environ.get("AV_CAS_ISOLATION") == "isolated":
        return
    async with async_session_factory() as system:
        system.info["bypass_rls"] = True
        count = (await system.execute(select(func.count()).select_from(DBTenant))).scalar()
    if count > 1:
        raise HTTPException(status_code=409, detail="needs AV_CAS_ISOLATION=isolated when there are several tenants")


def probe(kind: str, config: dict, tenant_id: str) -> None:
    """Writes, reads, lists and deletes one small object, and refuses addresses a customer must not reach."""
    client = backends.remote(kind, config, tenant_id)
    url = backends.endpoint_of(kind, config, client)
    if url and edition.block_private_urls():
        try:
            netguard.check_url(url)
        except netguard.BlockedURL as exc:
            raise backends.BackendError(str(exc))
    data = os.urandom(64)
    sha256 = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "probe"
        path.write_bytes(data)
        client.put(sha256, path)
    try:
        if b"".join(client.open(sha256)) != data or client.stat(sha256) != len(data):
            raise backends.BackendError("the bucket returned something else than was written")
        if sha256 not in {name for name, _ in client.list()}:
            raise backends.BackendError("listing the bucket does not show what was written")
    finally:
        client.delete(sha256)


def _shown(row: DBStorageBackend) -> dict:
    return {"id": row.id, "kind": row.kind, "active": row.active,
            **{k: v for k, v in row.config.items() if k not in _SECRETS[row.kind]},
            "verified_at": row.verified_at.isoformat() if row.verified_at else None}


async def _counts(db, tenant_id: str, row: DBStorageBackend | None) -> dict:
    total = (await db.execute(select(func.count()).select_from(DBObject)
                              .where(DBObject.tenant_id == tenant_id))).scalar()
    away = (await db.execute(select(func.count()).select_from(DBObjectLocation).where(
        DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.backend_id.is_not(None)))).scalar()
    there = 0
    if row is not None:
        there = (await db.execute(select(func.count()).select_from(DBObjectLocation).where(
            DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.backend_id == row.id))).scalar()
    return {"objects": total, "on_disk": total - away, "in_buckets": away, "in_active_bucket": there}


@router.get("/api/storage")
async def status(request: Request, db=Depends(get_session)):
    tenant_id, _ = await _admin(db, request)
    row = await active(db, tenant_id)
    return {"backend": _shown(row) if row else None, **await _counts(db, tenant_id, row)}


@router.post("/api/storage/connect")
async def connect(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = await _admin(db, request)
    kind, given = body.get("kind"), body.get("config")
    if kind not in _SECRETS or not isinstance(given, dict):
        raise HTTPException(status_code=422, detail="kind is s3 or azure, with its config")
    allowed = (*_REQUIRED[kind], *_SECRETS[kind], *_OPTIONAL[kind])
    missing = [k for k in (*_REQUIRED[kind], *_SECRETS[kind]) if not isinstance(given.get(k), str) or not given[k]]
    if missing or set(given) - set(allowed) or not all(isinstance(v, str) for v in given.values()):
        raise HTTPException(status_code=422, detail=f"{kind} needs {', '.join((*_REQUIRED[kind], *_SECRETS[kind]))}"
                                                    f" and may set {', '.join(_OPTIONAL[kind])}")
    if not encrypt_value("x").startswith(VALUE_PREFIX):
        raise HTTPException(status_code=409, detail="set AV_SECRET_KEY on the server first: keys are stored encrypted")
    await _isolated_enough(db)
    try:
        await asyncio.to_thread(probe, kind, given, tenant_id)
    except backends.BackendError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    for old in (await db.execute(select(DBStorageBackend).where(DBStorageBackend.tenant_id == tenant_id))).scalars():
        old.active = False
    config = {k: encrypt_value(v) if k in _SECRETS[kind] else v for k, v in given.items()}
    row = DBStorageBackend(tenant_id=tenant_id, kind=kind, config=config, active=True, verified_at=utcnow_naive())
    db.add(row)
    await db.flush()
    _audit(db, who, "storage.connect", tenant_id, {"backend_id": row.id, "kind": kind})
    await db.commit()
    return _shown(row)


@router.post("/api/storage/test")
async def test_connection(request: Request, db=Depends(get_session)):
    tenant_id, who = await _admin(db, request)
    row = await active(db, tenant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no bucket is connected")
    config = {k: decrypt_value(v) if k in _SECRETS[row.kind] else v for k, v in row.config.items()}
    try:
        await asyncio.to_thread(probe, row.kind, config, tenant_id)
    except backends.BackendError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    row.verified_at = utcnow_naive()
    _audit(db, who, "storage.test", tenant_id, {"backend_id": row.id})
    await db.commit()
    return _shown(row)


@router.post("/api/storage/disconnect")
async def disconnect(request: Request, db=Depends(get_session)):
    """New uploads go to disk again. What is in the bucket stays there and stays readable until it is moved."""
    tenant_id, who = await _admin(db, request)
    row = await active(db, tenant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no bucket is connected")
    row.active = False
    _audit(db, who, "storage.disconnect", tenant_id, {"backend_id": row.id})
    await db.commit()
    return await _counts(db, tenant_id, None)


# -- cold storage ------------------------------------------------------------------

async def needed_by_refs(db, tenant_id: str) -> tuple[set, set]:
    """(objects any branch tip or tag needs, objects any commit refers to) of one tenant."""
    from .gc_mark import TreeRow, mark_alive

    trees = [TreeRow(*row) for row in (await db.execute(select(
        DBTree.tenant_id, DBTree.tree_hash, DBTree.child_tree_hash, DBTree.object_hash, DBTree.layers,
        DBTree.chunks, DBTree.blocks).where(DBTree.tenant_id == tenant_id))).all()]
    every = [(tenant_id, root) for root in (await db.execute(
        select(DBCommit.root_tree_hash).where(DBCommit.tenant_id == tenant_id))).scalars()]
    tips = [(tenant_id, root) for root in (await db.execute(select(DBCommit.root_tree_hash).join(
        DBRef, (DBRef.commit_hash == DBCommit.hash) & (DBRef.tenant_id == DBCommit.tenant_id)).where(
        DBCommit.tenant_id == tenant_id, DBRef.deleted_at.is_(None)))).scalars()]
    return (mark_alive(trees, tips)[0].get(tenant_id, set()), mark_alive(trees, every)[0].get(tenant_id, set()))


async def cool_down(db, now: datetime | None = None) -> int:
    """The daily job: file data that no tip or tag needs and that is older than the workspace's limit goes cold."""
    now = now or utcnow_naive()
    moved = 0
    rows = (await db.execute(select(DBStorageBackend).where(DBStorageBackend.active.is_(True)))).scalars().all()
    for backend in rows:
        days = backend.config.get("cold_after_days")
        if not days:
            continue
        needed, referred = await needed_by_refs(db, backend.tenant_id)
        old = (await db.execute(select(DBObjectLocation).join(
            DBObject, (DBObject.tenant_id == DBObjectLocation.tenant_id) & (DBObject.hash == DBObjectLocation.hash)
        ).where(DBObjectLocation.backend_id == backend.id, DBObjectLocation.tier == "hot",
                DBObject.created_at < now - timedelta(days=days),
                (DBObjectLocation.restored_until.is_(None)) | (DBObjectLocation.restored_until < now)))).scalars()
        for location in old.all():
            if location.hash in needed or location.hash not in referred:
                continue  # still in use, or not file data at all (a policy pack, a lesson)
            try:
                await asyncio.to_thread(client_of(backend).cool, location.hash)
            except backends.BackendError:
                continue
            location.tier, location.restore_requested_at = "cold", None
            moved += 1
        await db.commit()
    return moved


@router.post("/api/storage/cold")
async def set_cold(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """`after_days`: move unneeded file data to the bucket's cold class after that many days; null turns it off."""
    tenant_id, who = await _admin(db, request)
    principal = getattr(request.state, "principal", None)
    await plan_state.require_feature(db, tenant_id, "cold_storage", principal.platform_role if principal else None)
    days = body.get("after_days")
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650):
        raise HTTPException(status_code=422, detail="after_days is 1 to 3650, or null")
    row = await active(db, tenant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no bucket is connected")
    row.config = {**row.config, "cold_after_days": days}
    _audit(db, who, "storage.cold", tenant_id, {"after_days": days})
    await db.commit()
    return _shown(row)


def _copy(sha256: str, source, target) -> int:
    """Copies one object and checks what arrived by reading it back. Returns its size."""
    with tempfile.TemporaryDirectory() as folder:
        path, digest, size = Path(folder) / "object", hashlib.sha256(), 0
        with open(path, "wb") as handle:
            for chunk in source.open(sha256):
                digest.update(chunk)
                size += len(chunk)
                handle.write(chunk)
        if digest.hexdigest() != sha256:
            raise HashMismatch("the source copy does not match its hash")
        target.put(sha256, path)
    check = hashlib.sha256()
    for chunk in target.open(sha256):
        check.update(chunk)
    if check.hexdigest() != sha256:
        raise HashMismatch("the new copy does not match its hash")
    return size


@router.post("/api/storage/migrate")
async def migrate(request: Request, body: dict = Body(default={}), db=Depends(get_session)):
    """Moves one batch to the connected bucket (`to: bucket`) or back (`to: local`). Call until `remaining` is 0.
    An old copy is removed only after the new one was read back and matched."""
    from .server import CAS_ISOLATION, storage

    tenant_id, who = await _admin(db, request)
    to, keep = body.get("to", "bucket"), bool(body.get("keep_old"))
    limit = body.get("limit", BATCH)
    if to not in ("bucket", "local") or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise HTTPException(status_code=422, detail="to is bucket or local; limit is 1 to 500")
    target_row = await active(db, tenant_id) if to == "bucket" else None
    if to == "bucket" and target_row is None:
        raise HTTPException(status_code=404, detail="no bucket is connected")
    local = backends.LocalBackend(storage, tenant_id if CAS_ISOLATION == "isolated" else None)
    target = client_of(target_row) if target_row else local

    pending = select(DBObject.hash, DBObjectLocation.backend_id).outerjoin(
        DBObjectLocation, (DBObjectLocation.tenant_id == DBObject.tenant_id)
        & (DBObjectLocation.hash == DBObject.hash)).where(DBObject.tenant_id == tenant_id)
    pending = pending.where(DBObjectLocation.backend_id.is_distinct_from(target_row.id)) if target_row \
        else pending.where(DBObjectLocation.backend_id.is_not(None))
    skip = [h for h in body.get("skip", []) if isinstance(h, str)][:1000]
    if skip:
        pending = pending.where(DBObject.hash.not_in(skip))
    total = (await db.execute(select(func.count()).select_from(pending.subquery()))).scalar()
    moved, failed = 0, []
    for sha256, source_id in (await db.execute(pending.order_by(DBObject.hash).limit(limit))).all():
        source = local
        if source_id is not None:
            source = client_of(await db.get(DBStorageBackend, source_id))
        try:
            location = await db.get(DBObjectLocation, (tenant_id, sha256))
            if location is not None and location.tier == "cold" and not await _readable(db, location, source):
                raise ColdStorageRestoreStarted()
            await asyncio.to_thread(_copy, sha256, source, target)
        except (backends.BackendError, OSError) as exc:
            failed.append({"hash": sha256, "reason": failure_reason(exc)})
            continue
        await db.execute(delete(DBObjectLocation).where(
            DBObjectLocation.tenant_id == tenant_id, DBObjectLocation.hash == sha256))
        if target_row is not None:
            db.add(DBObjectLocation(tenant_id=tenant_id, hash=sha256, backend_id=target_row.id))
        await db.flush()
        moved += 1
        if not keep and not await holds.tenant_is_held(db, tenant_id):
            await db.commit()  # the new place is recorded before the old copy goes
            try:
                await asyncio.to_thread(source.delete, sha256)
            except (backends.BackendError, OSError):
                pass  # a leftover copy costs space, nothing else
    await recount(db, tenant_id)
    _audit(db, who, "storage.migrate", tenant_id, {"to": to, "moved": moved, "failed": len(failed)})
    await db.commit()
    return {"moved": moved, "failed": failed, "remaining": total - moved - len(failed)}

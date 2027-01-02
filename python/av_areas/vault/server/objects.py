"""Part of the registry server: objects."""


import asyncio
import os
import re
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from av_server.models import DBObject, DEFAULT_TENANT_ID
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.exc import IntegrityError
from av_server.services.limits import MAX_UPLOAD_BYTES
from pathlib import Path
from av_server.services.store import _cas_tenant_id, storage
from av_server.services.auth import _principal
from av_server.services.quota import _quota_of, _storage_full
from av_server import backends, own_storage, usage
from av_server.redis_cache import cache
from av_server.database import get_session
from av_core import codec as objcodec
from sqlalchemy import select
from fastapi import APIRouter


router = APIRouter()


class _UploadTooLarge(Exception):
    pass


async def _spool_encoded(stream) -> tuple[Any, int]:
    """Writes an avz1 request body to a temporary file (bounded by whatever limiter wraps `stream`) and returns it with
    the raw length its header declares. Decoding from a file keeps memory flat whatever the compression ratio."""
    import tempfile

    spool = tempfile.TemporaryFile(dir=storage.base_path)
    buf = bytearray()
    try:
        async for chunk in stream:
            buf.extend(chunk)
            if len(buf) >= 4 * 1024 * 1024:
                await asyncio.to_thread(spool.write, bytes(buf))
                buf.clear()
        if buf:
            await asyncio.to_thread(spool.write, bytes(buf))
        spool.seek(0)
        try:
            raw_len = objcodec.parse_header(spool.read(objcodec.HEADER_LEN))[2]
        except objcodec.CodecError as exc:
            raise ValueError(str(exc)) from None
        spool.seek(0)
        return spool, raw_len
    except BaseException:
        spool.close()
        raise


async def _decoded_stream(spool, max_raw: int | None):
    """The raw bytes of an avz1 spool, block by block, off the event loop; closes the spool when done."""
    gen = objcodec.iter_decoded(spool, max_raw)
    done = object()
    try:
        while True:
            block = await asyncio.to_thread(next, gen, done)
            if block is done:
                return
            yield block
    except objcodec.CodecError as exc:
        raise ValueError(str(exc)) from None
    finally:
        spool.close()


async def _limited_stream(stream, max_bytes: int):
    """Re-yields `stream`'s chunks, raising `_UploadTooLarge` the moment the running
    total passes `max_bytes` -- the storage layer's `except Exception` cleanup then
    removes the temp file it was writing."""
    seen = 0
    async for chunk in stream:
        seen += len(chunk)
        if seen > max_bytes:
            raise _UploadTooLarge(seen)
        yield chunk


# ---------------------------------------------------------------------------
# Objects (CAS blobs)
# ---------------------------------------------------------------------------

@router.post("/api/objects/{hash}")
async def upload_object(
    hash: str, request: Request, db: AsyncSession = Depends(get_session)
) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")

    cas_tenant_id = _cas_tenant_id(request)

    # Fast path: Bloom Filter check before hitting DB
    might_exist = await cache.check_hash_exists(hash, cas_tenant_id)
    if might_exist:
        stmt = select(DBObject).where(DBObject.hash == hash)
        # Isolated mode ONLY: scope the existence check to the caller's own tenant, so
        # tenant B never sees a 409 for content only tenant A has ever uploaded (the
        # exact data-loss shape WP-21's own design review caught -- see CAS_ISOLATION's
        # module comment). Shared mode (default) deliberately does NOT add this filter:
        # a global existence check across every tenant IS what "shared" means, and
        # every pre-v1.3.3 deployment already depends on that for cross-tenant dedup.
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        if result.scalar_one_or_none():
            return Response(status_code=409, content="Object already exists")

    quota_tenant, limit = await _quota_of(request, db)
    bucket = await own_storage.active(db, quota_tenant)
    if bucket is not None:
        limit = None  # the workspace's own bucket does not count against the plan
    declared = request.headers.get("content-length")
    # Refused before the body is read when it cannot fit; the binding check is the reservation below.
    if limit is not None and declared is not None and declared.isdigit() \
            and await usage.used(db, quota_tenant) + int(declared) > limit:
        raise _storage_full()

    if MAX_UPLOAD_BYTES > 0:
        if declared is not None and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        body = _limited_stream(request.stream(), MAX_UPLOAD_BYTES)
    else:
        body = request.stream()
    encoding = request.headers.get("x-av-object-encoding")
    if encoding:
        if encoding != objcodec.ENCODING:
            raise HTTPException(status_code=415, detail=f"unsupported object encoding: only {objcodec.ENCODING} is accepted")
        try:
            spool, raw_len = await _spool_encoded(body)
        except _UploadTooLarge:
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # The decoded size is what is stored, so the size limits apply to it, before anything is written.
        if (MAX_UPLOAD_BYTES > 0 and raw_len > MAX_UPLOAD_BYTES) or (
                limit is not None and await usage.used(db, quota_tenant) + raw_len > limit):
            spool.close()
            if limit is not None and not (MAX_UPLOAD_BYTES > 0 and raw_len > MAX_UPLOAD_BYTES):
                raise _storage_full()
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        body = _decoded_stream(spool, MAX_UPLOAD_BYTES if MAX_UPLOAD_BYTES > 0 else None)

    try:
        path = await storage.store_object(hash, body, cas_tenant_id)
        size = path.stat().st_size
        if bucket is not None:
            try:
                await own_storage.put_upload(db, bucket, hash, path)
            except backends.BackendError as exc:
                path.unlink(missing_ok=True)  # a leftover would make the next HEAD claim the object exists
                raise HTTPException(status_code=502, detail=f"own storage refused the upload: {exc}")
        # A refused or duplicate upload rolls this back; its file is swept by garbage collection.
        elif not await usage.reserve(db, quota_tenant, size, limit):
            raise _storage_full()
        db.add(DBObject(hash=hash, size=size))
        await db.commit()
        if bucket is not None:
            path.unlink(missing_ok=True)
        elif os.getenv("AV_SERVER_COMPRESS", "").strip().lower() in ("1", "on", "true", "yes"):
            await asyncio.to_thread(objcodec.compress_file, path)  # quota and DB keep the raw size
        await cache.add_hash(hash, cas_tenant_id)
        return Response(status_code=201)
    except HTTPException:
        await db.rollback()
        raise
    except _UploadTooLarge:
        raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        # A concurrent upload of the same hash (same tenant, same hash -- the composite
        # PK is (tenant_id, hash)) inserted the row first. CAS is idempotent (identical
        # content), so treat the duplicate as success rather than a 500.
        await db.rollback()
        await cache.add_hash(hash, cas_tenant_id)
        return Response(status_code=409, content="Object already exists")
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))


class _LargeChunkFileResponse(FileResponse):
    """FileResponse with 1 MB reads: the default 64 KB costs a thread hop per chunk, which dominated a multi-MB download."""

    chunk_size = 1024 * 1024


@router.get("/api/objects/{hash}")
async def download_object(hash: str, request: Request) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    obj_path = storage.get_object_path(hash, _cas_tenant_id(request))
    if not obj_path:
        away = await own_storage.download(_principal(request).tenant_id or DEFAULT_TENANT_ID, hash, request)
        if away is None:
            raise HTTPException(status_code=404, detail="Object not found")
        return away

    # V1.6.0: was a hand-rolled 8MB-chunked StreamingResponse with no Range/ETag/caching
    # support at all -- every partial-fetch/resume had to re-download the whole object, and
    # nothing was ever cacheable. An object's hash IS its content address (immutable by the
    # CAS invariant, never mutated in place), so `ETag: "<hash>"` and a permanent
    # `Cache-Control` are exact, not approximations -- unlike an ETag on mutable content,
    # this one can never go stale. Starlette's FileResponse sets Content-Length, honors
    # `Range` requests (206 Partial Content, via os.stat + sendfile where available), and
    # handles `If-None-Match`/conditional requests against the ETag automatically.
    headers = {"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{hash}"',
               "Vary": "X-AV-Accept-Object-Encoding"}
    wants_encoded = request.headers.get("x-av-accept-object-encoding") == objcodec.ENCODING
    encoded = await asyncio.to_thread(objcodec.is_encoded, obj_path)
    if wants_encoded:
        headers["ETag"] = f'"{hash}-{objcodec.ENCODING}"'
        packed = obj_path if encoded else await asyncio.to_thread(_pack_for_download, obj_path)
        if packed is not None:
            headers["X-AV-Object-Encoding"] = objcodec.ENCODING
            if encoded:
                return _LargeChunkFileResponse(packed, media_type="application/octet-stream", headers=headers)
            return StreamingResponse(_drain(packed), media_type="application/octet-stream", headers=headers)
        headers["ETag"] = f'"{hash}"'
    if encoded:
        size = objcodec.decoded_size(obj_path)
        wanted = _one_range(request.headers.get("range", ""), size)
        if wanted is not None:  # a compressed object is read from the middle too, by its frames
            start, end = wanted
            headers.update({"Content-Range": f"bytes {start}-{end - 1}/{size}", "Content-Length": str(end - start)})
            return StreamingResponse(objcodec.iter_range(obj_path, start, end), status_code=206,
                                     media_type="application/octet-stream", headers=headers)
        headers["Content-Length"] = str(size)
        return StreamingResponse(objcodec.iter_object(obj_path), media_type="application/octet-stream", headers=headers)
    return _LargeChunkFileResponse(obj_path, media_type="application/octet-stream", headers=headers)


def _pack_for_download(path: Path):
    """A raw object's avz1 form in a temporary file, or None when compressing would not pay off."""
    import tempfile

    size = path.stat().st_size
    if size < objcodec.MIN_SIZE:
        return None
    with open(path, "rb") as src:
        stride = objcodec.pick_stride(src.read(objcodec.SAMPLE))
        if stride is None:
            return None
        src.seek(0)
        packed = tempfile.TemporaryFile(dir=storage.base_path)
        if objcodec.encode_stream(src, size, packed, stride) >= size:
            packed.close()
            return None
    packed.seek(0)
    return packed


def _one_range(header: str, size: int) -> tuple[int, int] | None:
    """(start, end) of a single `bytes=a-b` or `bytes=a-` request inside an object of `size` bytes; None otherwise, and the
    whole object is then sent."""
    found = re.match(r"^bytes=(\d+)-(\d*)$", header)
    if found is None:
        return None
    start, last = int(found[1]), int(found[2]) if found[2] else size - 1
    return (start, min(last + 1, size)) if start < size and start <= last else None


def _drain(handle):
    with handle:
        while block := handle.read(1024 * 1024):
            yield block


@router.head("/api/objects/{hash}")
async def head_object(
    hash: str, request: Request, db: AsyncSession = Depends(get_session)
) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")

    cas_tenant_id = _cas_tenant_id(request)
    might_exist = await cache.check_hash_exists(hash, cas_tenant_id)
    if might_exist:
        stmt = select(DBObject).where(DBObject.hash == hash)
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        obj = result.scalar_one_or_none()
        if obj:
            return Response(status_code=200, headers={"Content-Length": str(obj.size)})
    else:
        # Bloom says no → quick fallback to filesystem for safety
        size = storage.get_object_size(hash, cas_tenant_id)
        if size is not None:
            return Response(status_code=200, headers={"Content-Length": str(size)})

    return Response(status_code=404)

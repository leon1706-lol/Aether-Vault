"""Part of the registry server: store."""


import json
import os
import re
from sqlalchemy.ext.asyncio import AsyncSession
from ..storage import CASStorage
from ..models import DBImproverVersion, DBObject, DEFAULT_TENANT_ID
from fastapi import HTTPException, Request
from typing import Optional
from pathlib import Path
from .auth import _principal
from .. import edition, own_storage
from av_core import codec as objcodec
from sqlalchemy import select


DATA_DIR = Path(os.environ.get("AV_DATA_DIR", "/data"))
storage = CASStorage(DATA_DIR, legacy_fallback=not edition.is_cloud())

# Physical per-tenant CAS object storage separation — OFF by default ("shared": one
# global dedup domain, as always). "isolated" physically separates every tenant's
# objects/trees on disk AND in the Bloom filter, at a real cost: cross-tenant dedup is
# lost entirely (identical bytes held by k tenants stored k times); intra-tenant dedup
# is unaffected. See development/architecture.md's Tenancy Isolation Contract.
CAS_ISOLATION: str = os.environ.get("AV_CAS_ISOLATION", "shared")
if CAS_ISOLATION not in ("shared", "isolated"):
    raise RuntimeError(f"AV_CAS_ISOLATION must be 'shared' or 'isolated', got {CAS_ISOLATION!r}")


def _cas_tenant_id(request: Request) -> str | None:
    """The tenant_id CAS storage/cache/DB-existence-checks should scope to for THIS
    request -- `None` under the default `shared` isolation mode, or the caller's real
    tenant once an operator opts into `AV_CAS_ISOLATION=isolated`."""
    if CAS_ISOLATION != "isolated":
        return None
    return _principal(request).tenant_id or DEFAULT_TENANT_ID


# ---------------------------------------------------------------------------
# RSI R1 (v1.3.1): improver versioning, self-edit change sets, signed policy packs,
# capability canaries, project freeze. Every artifact row here indexes a CAS object
# uploaded through the normal object flow BEFORE this call, mirroring `link_run_avh()`.
# ---------------------------------------------------------------------------

async def _object_exists(db: AsyncSession, object_id: str, cas_tenant_id: str | None = None) -> bool:
    """`cas_tenant_id`: None under `shared` isolation (unscoped). Under `isolated` mode,
    scoped to the caller's own tenant so a caller can't "prove" they hold an object
    merely because some other tenant uploaded identical content."""
    stmt = select(DBObject.hash).where(DBObject.hash == object_id)
    if cas_tenant_id is not None:
        stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
    return bool((await db.execute(stmt)).scalar_one_or_none())


def _require_uploaded_object_id(field: str, object_id: Optional[str]) -> str:
    if not object_id or not re.match(r"^[a-f0-9]{64}$", object_id):
        raise HTTPException(status_code=422, detail=f"{field} must be a sha256 hex hash")
    return object_id


async def _fetch_improver(db: AsyncSession, improver_id: str) -> Optional[DBImproverVersion]:
    return (await db.execute(
        select(DBImproverVersion).where(DBImproverVersion.id == improver_id)
    )).scalar_one_or_none()


async def _read_cas_text(db: AsyncSession, object_id: str | None, tenant_id: str | None) -> Optional[str]:
    """One stored object as text, from disk or from the workspace's bucket. `tenant_id` is the CAS scope."""
    path = storage.get_object_path(object_id, tenant_id) if object_id else None
    if path:
        try:
            return b"".join(objcodec.iter_object(Path(path))).decode("utf-8", errors="replace")
        except (OSError, objcodec.CodecError):
            return None
    data = await own_storage.read_bytes(db, tenant_id or DEFAULT_TENANT_ID, object_id) if object_id else None
    return None if data is None else data.decode("utf-8", errors="replace")


async def _read_cas_json(db: AsyncSession, object_id: str | None, tenant_id: str | None) -> Optional[dict]:
    try:
        doc = json.loads(await _read_cas_text(db, object_id, tenant_id) or "")
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None

"""Objects that database rows name and no commit tree holds. The collection keeps them, and everything the JSON
documents among them name, as `av_engine.localgc.reachable` does for a local repository."""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from sqlalchemy import select

from av_core import codec as objcodec
from . import own_storage
from .models import (
    DBActionLog,
    DBCanaryResult,
    DBChangeSet,
    DBCommit,
    DBEvalSuite,
    DBImproverVersion,
    DBLessons,
    DBObject,
    DBPlan,
    DBPolicyPack,
    DBRun,
    DBToolManifest,
)

# Every column that holds an object id. A new one belongs here, or in NOT_OBJECTS with the reason.
ROOTS = (
    (DBActionLog, "object_id"),
    (DBCanaryResult, "suite_object_id"),
    (DBChangeSet, "object_id"),
    (DBCommit, "env_snapshot_id"),
    (DBEvalSuite, "object_id"),
    (DBImproverVersion, "manifest_object_id"),
    (DBLessons, "object_id"),
    (DBPlan, "object_id"),
    (DBPolicyPack, "object_id"),
    (DBRun, "avh_object_id"),
    (DBRun, "env_snapshot_id"),
    (DBToolManifest, "object_id"),
)
NOT_OBJECTS: dict[tuple[str, str], str] = {}

_ID = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_MAX_DOCUMENT = 4 * 1024 * 1024  # documents that name other objects are small JSON
logger = logging.getLogger("av.gc")


async def root_hashes(db, storage, isolation: str) -> dict[str, set[str]]:
    """Per workspace, every id a row names and every id the JSON documents among them name. `db` must be a
    bypass session."""
    found: dict[str, set[str]] = {}
    for model, name in ROOTS:
        column = getattr(model, name)
        for tenant_id, object_id in (await db.execute(
                select(model.tenant_id, column).where(column.is_not(None)).distinct())).all():
            found.setdefault(tenant_id, set()).add(object_id)
    for tenant_id, ids in found.items():
        scope = tenant_id if isolation == "isolated" else None
        pending = list(ids)
        while pending:
            object_id = pending.pop()
            data = await _document(db, storage, tenant_id, scope, object_id)
            if data is None:
                # What it names is unknown, so nothing of this workspace may go.
                logger.warning("cannot read document %s of workspace %s: keeping all its objects", object_id, tenant_id)
                ids.update((await db.execute(
                    select(DBObject.hash).where(DBObject.tenant_id == tenant_id))).scalars())
                break
            if data[:1] in (b"{", b"["):
                new = {match.decode() for match in _ID.findall(data)} - ids
                ids |= new
                pending.extend(new)
    return found


async def _document(db, storage, tenant_id: str, scope: str | None, object_id: str) -> bytes | None:
    """The bytes of a small stored object; empty for one that is missing or too big to name others; None for one
    that is there and cannot be read."""
    if not re.fullmatch(r"[0-9a-f]{64}", object_id):
        return b""
    path = storage.get_object_path(object_id, scope)
    if path:
        return await asyncio.to_thread(_read_small, Path(path))
    if await own_storage.backend_of(db, tenant_id, object_id) is None:
        return b""
    size = (await db.execute(select(DBObject.size).where(
        DBObject.tenant_id == tenant_id, DBObject.hash == object_id))).scalar_one_or_none()
    if (size or 0) > _MAX_DOCUMENT:
        return b""
    return await own_storage.read_bytes(db, tenant_id, object_id)


def _read_small(path: Path) -> bytes | None:
    data = bytearray()
    try:
        for block in objcodec.iter_object(path):
            data += block
            if len(data) > _MAX_DOCUMENT:
                return b""
    except (OSError, objcodec.CodecError):
        return None
    return bytes(data)

"""The Plugin Store for the web UI, which shows it and installs nothing: the signed index is read and checked here."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from . import authz
from .database import get_session
from .audit import audit as _audit
from .callers import caller as _caller
from .workload import _NAME

router = APIRouter()
logger = logging.getLogger(__name__)
KEPT_FOR = 600
_cache: tuple[float, dict[str, Any]] | None = None


def _read() -> dict[str, Any]:
    """AV's own plugins and the store's. An unreachable or refused store leaves the own ones, and says why."""
    from av_integrations.plugins import builtin, store

    own = builtin.entries()
    try:
        index = store.fetch()
    except Exception as exc:  # noqa: BLE001 - whatever the store does, the screen still shows what ships with AV
        logger.warning("plugin store not available: %s", exc)
        return {"plugins": own, "note": "The store cannot be read at the moment; only the included plugins are shown."}
    listed = {entry["id"] for entry in index.entries()}
    note = "The store cannot be reached; this is an earlier copy." if index.stale else ""
    return {"plugins": index.entries() + [e for e in own if e["id"] not in listed], "note": note}


@router.get("/api/store/index")
async def store_index() -> dict[str, Any]:
    """The plugins the store lists, at most ten minutes old."""
    global _cache
    now = time.monotonic()
    if _cache is None or now - _cache[0] > KEPT_FOR:
        _cache = (now, await asyncio.to_thread(_read))
    return _cache[1]


_EVENTS = ("installed", "refused", "enabled", "disabled", "removed", "rolled-back")


@router.post("/api/store/events", status_code=201)
async def plugin_event(body: dict[str, Any], request: Request, db=Depends(get_session)) -> dict[str, bool]:
    """A client says what it did with a plugin; the line goes to the audit log under the caller's name."""
    _, tenant_id, who = _caller(request)
    if not authz.has_scope(getattr(request.state, "scopes", None), "write"):
        raise HTTPException(status_code=403, detail="scope_denied: write is required")
    event, plugin = str(body.get("event", "")), str(body.get("plugin", ""))
    if event not in _EVENTS or not _NAME.fullmatch(plugin):
        raise HTTPException(status_code=422, detail="an event and a plugin id are needed")
    _audit(db, who, f"plugin.{event}", tenant_id,
           {"plugin": plugin, "version": str(body.get("version", ""))[:40], "reason": str(body.get("reason", ""))[:200]})
    await db.commit()
    return {"recorded": True}

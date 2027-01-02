"""A workspace's own bucket, as the registry keeps it."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository

from .. import contracts


def _call(context, what: str, method: str, path: str, body: dict | None = None):
    return remote.administer(remote.registry(repository(context)), method, path, what=what, json=body,
                             missing="No bucket is connected.")


def connect(request: contracts.ConnectStorage, context) -> dict:
    return _call(context, "storage connect", "POST", "/api/storage/connect",
                 {"kind": request.kind, "config": {key: value for key, value in request.config.items() if value}})


def check_bucket(request: contracts.Nothing, context) -> dict:
    return _call(context, "storage test", "POST", "/api/storage/test", {})


def status(request: contracts.Nothing, context) -> dict:
    return _call(context, "storage status", "GET", "/api/storage")


def migrate(request: contracts.MigrateStorage, context) -> dict:
    """Moves a batch at a time until nothing is left or nothing moves; `context.extra["progress"]` hears each batch."""
    moved, failed = 0, []
    progress = context.extra.get("progress")
    while True:
        data = _call(context, "storage migrate", "POST", "/api/storage/migrate",
                     {"to": request.target, "keep_old": request.keep_old, "limit": request.batch,
                      "skip": [f["hash"] for f in failed]})
        moved += data["moved"]
        failed += data["failed"]
        if progress:
            progress(moved, data["remaining"])
        if data["remaining"] <= 0 or not (data["moved"] or data["failed"]):
            break
    if failed:
        raise AVError("validation", f"{len(failed)} file(s) could not be moved, first: {failed[0]['reason']}",
                      {"moved": moved, "failed": failed})
    return {"moved": moved, "failed": []}


def cold(request: contracts.ColdStorage, context) -> dict:
    return _call(context, "storage cold", "POST", "/api/storage/cold", {"after_days": request.after_days})


def disconnect(request: contracts.Nothing, context) -> dict:
    return _call(context, "storage disconnect", "POST", "/api/storage/disconnect", {})

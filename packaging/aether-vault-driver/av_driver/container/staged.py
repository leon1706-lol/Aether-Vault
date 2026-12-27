"""Verified copies of a version in a plain folder, for places where no filesystem can be mounted."""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from av_driver.cache.area import open_area
from av_driver.cache.hydrate import source_of
from av_driver.cache.service import ObjectService
from av_driver.core import config as config_mod
from av_driver.errors import DriverError
from av_driver.fs.host import read_entry
from av_driver.fs.manager import company_rules, open_repo
from av_driver.io.engine import Engine
from av_sdk import storage

_STEP = 4 << 20


def export(repo: dict[str, Any], ref: str, out: Path) -> dict[str, Any]:
    """Writes every file of `ref` below `out`, which must be empty. Every byte is verified before it is written."""
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise DriverError("validation", f"{out} is not empty")
    repository, scope = open_repo(repo)
    snapshot = repository.resolve(ref)
    if repo.get("kind") == "remote":
        company_rules(repository, "read-only", snapshot.commit)
    storage.safe_paths(snapshot.files)
    limits = config_mod.effective_limits(config_mod.load())
    cache, close = open_area(f"staged-{uuid.uuid4().hex[:12]}", budget_bytes=int(limits["disk_cache_gb"] * 2**30))
    engine = Engine(source_of(repository, True), cache.partial_dir(), workers=config_mod.engine_workers(limits),
                    inflight_bytes=int(limits["inflight_mb"]) << 20)
    total = 0
    try:
        service = ObjectService(cache, engine, scope, None)
        for name, entry in snapshot.files.items():
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as handle:
                for offset in range(0, entry.size, _STEP):
                    handle.write(read_entry(entry, service, None, offset, _STEP))
            os.chmod(target, 0o444)
            total += entry.size
    except storage.StorageError as error:  # pragma: no cover - `read_entry` already turns these into driver errors
        raise DriverError("integrity_failed", str(error)) from error
    finally:
        engine.close()
        close()
    return {"commit": snapshot.commit, "files": len(snapshot.files), "bytes": total}

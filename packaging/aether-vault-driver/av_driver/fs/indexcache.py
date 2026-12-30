"""Keeps the mount index of a commit in the shared cache and opens it again (the format is `fs/mountindex.py`).

The index is an ordinary cache object: the same budget, eviction, checks and access rights. Whatever goes wrong here, the
mount reads the commit as it always did."""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from av_driver.cache.store import Cache
from av_driver.core import state as state_mod
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fs import mountindex
from av_driver.fs.tree import Tree
from av_sdk.storage import Snapshot

PIN_SECONDS = 30 * 24 * 3600  # a mount unpins when it ends; this is for one whose runtime was killed
_HANDLED = (OSError, sqlite3.Error, DriverError, ValueError)
log = logging.getLogger("av_driver")


def pin_name(mount_id: str) -> str:
    return f"index-{mount_id}"


def _shared() -> Path | None:
    """The cache that outlives a mount; None while the cache module is switched off."""
    modules = state_mod.load()["modules"]
    return driver_home() / "cache" if not modules or "cache" in modules else None


def load(commit: str, scope: str, ref: str, system: str) -> tuple[Snapshot, mountindex.IndexTree, str] | None:
    """(snapshot, tree, the index's digest) for `commit`, when `scope` has an index that `system` can show as it is."""
    root = _shared()
    if root is None or not (root / "objects").is_dir():
        return None
    try:
        cache = Cache(root, budget_bytes=1 << 62)  # only looked into: nothing is dropped from here
        try:
            found = cache.index_of(commit, scope)
            if found is None:
                return None
            lease, payload = found
            with lease:
                index = mountindex.MountIndex.open(lease.path, commit)
                if index.payload != payload:
                    raise mountindex.Damaged("not the content that was saved")
                if system not in index.clean:
                    return None
                return index.snapshot(ref), index.tree(), lease.digest
        finally:
            cache.close()
    except _HANDLED as error:
        log.warning("mount index of %s is built again: %s", commit[:12], error)
        return None


def save(cache: Cache, snapshot: Snapshot, tree: Tree, scope: str, system: str) -> None:
    """Writes the index of a version that `system` shows under its own names."""
    if _shared() != cache.root:
        return
    try:
        data = mountindex.build(snapshot, tree, clean=(system,))
        handle, made = tempfile.mkstemp(dir=cache.partial_dir())
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            payload = hashlib.sha256(memoryview(data)[mountindex.HEADER.size:]).hexdigest()
            cache.save_index(snapshot.commit, Path(made), payload, scope)
        finally:
            Path(made).unlink(missing_ok=True)
    except _HANDLED as error:
        log.warning("no mount index for %s: %s", snapshot.commit[:12], error)


def usable(**mount: Any) -> bool:
    """Only the plain read-only view of one version is what an index holds, and only when nothing asks for the commit."""
    return not any(mount[name] for name in ("every", "compared", "layout", "branch", "back")) \
        and mount["mode"] == "read-only" and mount["on_demand"]

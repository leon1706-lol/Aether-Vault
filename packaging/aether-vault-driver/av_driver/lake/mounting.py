"""Mounting a data source: pin the listing, choose the folder, and hand the host to the same mount table as everything else."""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from av_driver.cache.area import open_area
from av_driver.cache.store import ROLLING
from av_driver.core import config as config_mod
from av_driver.core import safemode, workloads
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fs import mountpoint, naming
from av_driver.fs.writeback import SETTLE_SECONDS, UNSENT_LIMIT
from av_driver.fs.receipts import Receipt
from av_driver.fs.overlay import folder_for
from av_driver.io.limiter import Limiter
from av_driver.lake import NOTE
from av_driver.lake.blocks import BLOCK, Blocks, as_driver_error
from av_driver.lake.host import LakeHost, LakeOverlay
from av_driver.lake.listing import ListingTree, entry_of
from av_driver.lake.writeback import Uploader
from av_driver.rules import guarantee
from av_sdk import storage
from av_sdk.storage import Snapshot

READ_AHEAD = 4  # blocks


def shown_url(url: str) -> str:
    """The address as records, logs and receipts hold it: without a query, which can carry a signature."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")) if "://" in url else os.path.abspath(url)


def identity(url: str, env: dict[str, str]) -> str:
    """One cache and state folder per address and credential: another credential proves its own right to the data."""
    given = "\0".join(f"{k}={v}" for k, v in sorted(env.items()))
    return hashlib.sha256(f"{shown_url(url)}\0{given}".encode()).hexdigest()[:16]


class SourceReceipt(Receipt):
    """A receipt of source data names versions, not commits, and a hash only once one is known."""

    def __init__(self, path: Path, header: dict[str, Any], blocks: Blocks) -> None:
        super().__init__(path, header)
        self.blocks = blocks

    def document(self, complete: bool = False) -> dict[str, Any]:
        found = super().document(complete)
        for item in found["files"]:
            version = item["hash"].partition("\n")[0]
            item.update(version=version, hash=self.blocks.recorded(item["path"], version))
        return found


def _listing(source: Any, errors: Any, folder: Path, mount_id: str, fold_case: bool, offline: bool) -> ListingTree:
    last = folder / "last.sqlite"
    tree = ListingTree(folder / f"listing-{mount_id}.sqlite", time.time())
    try:
        if offline:
            if not last.is_file():
                raise DriverError("unavailable_offline", "this source was never mounted here, so it has no list to show offline")
            tree.copy_from(last)
        else:
            tree.fill(source.entries(), fold_case=fold_case)
            tree.save_as(last)
    except errors as error:
        tree.remove()
        raise as_driver_error(error) from error
    except BaseException:
        tree.remove()
        raise
    return tree


def _hold(listing: ListingTree, blocks: Blocks, mount_id: str) -> None:
    """`--guarantee complete`: every file is here, verified and protected, or the mount fails."""
    total = listing.total_size()
    if total > blocks.cache.budget:
        raise DriverError("mount_failed", f"--guarantee complete needs {total} bytes of cache and the limit is {blocks.cache.budget}")
    blocks.pin = f"complete-{mount_id}"
    for path, size, version in listing.files():
        for start in range(0, size, BLOCK):
            blocks.read(path, version, size, start, BLOCK)


def mount(manager: Any, spec: dict[str, Any]) -> dict[str, Any]:
    from av_driver.fs.manager import Mounted, read_records, receipt_path

    url, path = str(spec["source"]), str(spec["path"])
    mode = str(spec.get("mode", "read-only"))
    promise = str(spec.get("guarantee") or guarantee.ON_DEMAND)
    env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
    manager._not_over_own_mount(path, spec.get("name"))
    problem = mountpoint.problem(path, None)
    if problem:
        raise DriverError("mountpoint_invalid", problem)
    if promise not in guarantee.MODES or promise == guarantee.STRICT:
        raise DriverError("validation", "source data has no commit: use --guarantee on-demand, offline or complete")
    if spec.get("sync") and mode != "writeback":
        raise DriverError("validation", "--sync belongs to --mode writeback")
    offline = promise == guarantee.OFFLINE
    if mode != "read-only":
        safemode.require("write", "an editable mount")
    if mode == "writeback" and offline:
        raise DriverError("validation", "--mode writeback cannot be combined with --guarantee offline")
    adapter = manager.refusals(spec)
    if "://" not in url and Path(path).resolve().is_relative_to(Path(url).resolve()):
        raise DriverError("mountpoint_invalid", "the mount point is inside the folder it would show")
    library = storage.data_sources()
    source: Any = None
    if not offline:
        try:
            source = library.open_source(url, bool(spec.get("allow_private")), env)
        except library.SourceError as error:
            raise as_driver_error(error) from error
    if mode == "writeback" and not source.writable:
        raise DriverError("read_only", "this source can only be read: use --mode overlay")
    shown = shown_url(url)
    mark = identity(url, env)
    folder = driver_home() / "lake" / mark
    if mode == "writeback" and any(r.get("repo") == shown and r.get("mode") == mode for r in read_records()):
        raise DriverError("name_conflict", f"{shown} is already mounted for write-back")
    config = config_mod.load()
    limits = config_mod.effective_limits(config)
    mount_id = uuid.uuid4().hex[:12]
    cache, close_cache = open_area(mount_id, budget_bytes=int(limits["disk_cache_gb"] * 2**30),
                                   verify=guarantee.verify_level(promise, config_mod.repeat_check(config)[0]),
                                   min_free_bytes=int(limits.get("min_free_gb", 0) * 2**30))
    cache_bytes, rate = workloads.mount_limits(spec.get("workload"), spec.get("cache_limit"), spec.get("bandwidth"),
                                               limits.get("bandwidth_mbps"))
    scope = f"source:{mark}"
    if cache_bytes is not None:
        scope = f"{scope}{ROLLING}{spec.get('workload') or mount_id}"
        cache.set_quota(scope, cache_bytes)
    ahead = READ_AHEAD if int(limits.get("prefetch_mb", 0)) and not safemode.active() else 0
    blocks = Blocks(source, cache, scope, folder, offline=offline, errors=library.SourceError, limiter=Limiter(rate),
                    workers=config_mod.engine_workers(limits), ahead=ahead)
    listing = None
    try:
        fold = getattr(adapter, "naming", "posix") == "windows"
        listing = _listing(source, library.SourceError, folder, mount_id, fold, offline)
        if getattr(adapter, "naming", "posix") != "posix":
            refused = naming.plan({p: None for p, _s, _v in listing.files()}, adapter.naming)[1]
            if refused:
                raise DriverError("mount_failed", f"this system cannot show the source as it is: {'; '.join(refused[:10])}")
        host: Any
        if mode == "read-only":
            host = LakeHost(shown, blocks, listing)
        else:
            files = {p: entry_of(p, size, version) for p, size, version in listing.files()}
            snapshot = Snapshot("", shown, listing.timestamp, files, verified=False)
            name = f"{mark}-wb" if mode == "writeback" else f"{mark}-{spec.get('name') or mount_id}"
            temporary = bool(spec.get("temporary")) and mode == "overlay"
            root = driver_home() / "overlays" / f"lake-{name}"
            if mode == "overlay" and not (spec.get("name") or temporary):
                root = folder_for(root.parent, path, shown, f"lake-{name}")
            host = LakeOverlay(shown, blocks, snapshot, root)
            host.temporary = temporary
        if promise == guarantee.COMPLETE:
            _hold(listing, blocks, mount_id)
        record: dict[str, Any] = {"id": mount_id, "path": os.path.abspath(path), "name": spec.get("name"),
                                  "labels": spec.get("labels") or [], "repo": shown, "project": None, "ref": NOTE, "commit": "",
                                  "mode": mode, "adapter": adapter.name, "renamed": 0, "note": NOTE,
                                  "limits": list(getattr(adapter, "limits", ())), "started": time.time(), "runtime": os.getpid()}
        if promise != guarantee.ON_DEMAND:
            record["guarantee"] = promise
        if offline:
            absent = [p for p, size, version in listing.files() if not blocks.complete(p, version, size)]
            if absent:
                record["missing"], record["missing_files"] = len(absent), absent[:100]
        host.receipt = SourceReceipt(receipt_path(mount_id), {"mount": mount_id, "repository": shown, "note": NOTE, "ref": NOTE,
                                                              "commit": "", "name": record["name"], "labels": record["labels"],
                                                              "workload": spec.get("workload"), "started": record["started"]}, blocks)
        host.service = blocks
        if spec.get("system"):
            host.shared = True
        mounted = Mounted(record, host, blocks, cache, None, adapter)  # type: ignore[arg-type]
        mounted.close_cache = close_cache
        mounted.limit_scope = scope if cache_bytes is not None else ""
        mounted.spec = dict(spec)
    except BaseException:
        blocks.close()
        if listing is not None:
            listing.remove()
        cache.unpin(f"complete-{mount_id}")
        close_cache()
        raise
    mounted.on_close = listing.remove
    manager.serve(mounted)
    if mode == "writeback":
        unsent = spec.get("unsent_limit")
        mounted.committer = Uploader(host, source, library.SourceError, sync=bool(spec.get("sync")),
                                     settle=float(spec["settle"]) if spec.get("settle") is not None else SETTLE_SECONDS,
                                     limit=workloads.amount(unsent, "--unsent-limit") if unsent else UNSENT_LIMIT)
        record["writeback"] = shown
        mounted.committer.start()
    return dict(manager.listed(record))

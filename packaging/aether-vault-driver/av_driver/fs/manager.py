"""The mounts of one runtime: open the repository, build the verified read path, serve it through the platform adapter, record it
in `mounts.json`, and take it down again. Runs inside the runtime process; the CLI reaches it over the authenticated IPC."""
from __future__ import annotations

from collections.abc import Callable

import contextlib
import hashlib
import logging
import os
import platform
import tempfile
import threading
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from av_driver import kernel_windows
from av_driver.cache.hot import HotCopies
from av_driver.cache.hydrate import source_of
from av_driver.cache.memory import MemoryCache
from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.core import config as config_mod
from av_driver.core import nativecore
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.core import faults, safemode, trace
from av_driver.core import state as state_mod
from av_driver.compute import pools, topology
from av_driver.compute.pools import Placement
from av_driver.errors import DriverError
from av_driver.rules import refresh as refresh_rule
from av_driver.cache.area import open_area
from av_driver.cache.store import ROLLING
from av_driver.core import workloads
from av_driver.fs import checkpoints, difftree, indexcache, layouts, learn, mountpoint, naming, nativehost, programs, repair, writeback
from av_driver.fs.adapters import Adapter, default_adapter
from av_driver.fs.adapters.kernel import KernelAdapter
from av_driver.fs.history import HistoryHost
from av_driver.fs.archives import Archives, saved as saved_index
from av_driver.fs.host import MountHost, read_entry
from av_driver.fs.overlay import POINT_EVERY, Overlay, folder_for
from av_driver.fs.readahead import ReadAhead
from av_driver.fs.tree import without_collecting
from av_driver.fs import why as explain_mod
from av_driver.fs.receipts import Receipt
from av_driver.io import limiter
from av_driver.io.engine import Engine
from av_driver.rules import admission, guarantee, hints, policy
from av_sdk import storage

MOUNTS_VERSION = 1


def mounts_path() -> Path:
    return driver_home() / "mounts.json"


def receipt_path(mount_id: str) -> Path:
    return driver_home() / "receipts" / f"{mount_id}.json"


def read_records() -> list[dict[str, Any]]:
    data = read_versioned(mounts_path(), MOUNTS_VERSION, {"version": MOUNTS_VERSION, "mounts": []})
    return list(data.get("mounts", []))


def write_records(records: list[dict[str, Any]]) -> None:
    atomic_write_json(mounts_path(), {"version": MOUNTS_VERSION, "mounts": records})


_RECORDS = threading.Lock()


def update_records(keep: Callable[[dict[str, Any]], bool], *added: dict[str, Any]) -> None:
    """Read, filter and write as one step: mounts that start and end at the same moment must not lose each other's records."""
    with _RECORDS:
        write_records([r for r in read_records() if keep(r)] + list(added))


def open_repo(repo: dict[str, Any]) -> tuple[Any, str]:  # noqa: D401
    """(repository, scope) for {"kind": "local", "root"} or {"kind": "remote", "url", "project", "token"}. The scope names who is
    reading, so the cache never hands one scope's data to another without that scope's own proof."""
    if repo.get("kind") == "local":
        local = storage.open_repository(repo["root"])
        return local, f"local:{local.root}"
    if repo.get("kind") == "remote":
        token = repo.get("token")
        remote = storage.open_remote(repo["url"], repo["project"], token)
        return remote, storage.reader_scope(repo["url"], remote.project_id, token)
    raise DriverError("validation", "the repository must be a local folder or a registry project")


def _showable(snapshot: Any, system: str, rename: bool, mode: str) -> tuple[Any, int]:
    """The snapshot with the names this system can show, and how many were changed. Without `rename` a name that cannot be
    shown fails the mount; an overlay never renames, because its commit would carry the changed names."""
    shown, problems = naming.plan(snapshot.files, system)
    if not problems:
        return snapshot, 0
    if not rename or mode != "read-only":
        hint = "add --rename-conflicts to show them under changed names" if mode == "read-only" else "a writable mount cannot rename them"
        more = f" and {len(problems) - 10} more" if len(problems) > 10 else ""
        raise DriverError("mount_failed", f"this system cannot show the version as it is: {'; '.join(problems[:10])}{more}. {hint[0].upper()}{hint[1:]}.")
    return replace(snapshot, files={shown[path]: entry for path, entry in snapshot.files.items()}), len(problems)


log = logging.getLogger("av_driver")


def _hold(snapshot: Any, service: ObjectService, pin: str) -> None:
    """`--guarantee complete`: every piece is fetched, verified and protected from eviction, or the mount fails."""
    pieces = {p.digest: p.size for entry in snapshot.files.values() for p in entry.pieces}
    total = sum(pieces.values())
    if total > service.cache.budget:
        raise DriverError("mount_failed", f"--guarantee complete needs {total} bytes of cache and the limit is {service.cache.budget}")
    held = []
    for digest, size in pieces.items():
        service.cache.pin(pin, digest)  # before the download, so nothing that arrived is evicted by what comes next
    try:
        for future in service.warm(pieces, admission.FOREGROUND):
            future.result()
        for digest, size in pieces.items():
            with service.get(digest, size):
                held.append(digest)
    except storage.StorageError as error:
        raise DriverError("mount_failed", f"--guarantee complete: {error}") from error
    if not guarantee.ready(guarantee.COMPLETE, pieces, held):  # pragma: no cover - `get` raises rather than skip a piece
        raise DriverError("mount_failed", "--guarantee complete: not every piece could be protected")


def report(repository: Any, event: str, record: dict[str, Any]) -> None:
    """Tells the registry about a mount of a company that records them."""
    repository.driver_event({"event": event, "mount_id": record.get("id"), "project_id": record.get("project"),
                             "commit": record.get("commit"), "mode": record.get("mode"), "name": record.get("name"),
                             "host": platform.node()})


def company_rules(repository: Any, mode: str, commit: str) -> dict[str, Any]:
    """The registry's rules for this mount; refuses a mode or an unsigned commit they do not allow."""
    rules = repository.driver_policy()
    if not rules:
        return {}
    modes = rules.get("modes")
    signed_only = bool(rules.get("signed_only"))
    allowed = None if modes is None else [policy.MODES.index(m) for m in modes if m in policy.MODES]
    signed = signed_only and bool(commit) and repository.commit_signed(commit)
    if not policy.allows(allowed, policy.MODES.index(mode), signed_only, signed):
        why = "it is not signed" if signed_only and not signed else f"the mode {mode} is not allowed"
        if rules.get("audit_mounts"):
            report(repository, "denied", {"commit": commit, "mode": mode})
        raise DriverError("access_denied", f"your company's rules refuse this mount: {why}")
    return dict(rules)


def _writeback_branch(spec: dict[str, Any], repository: Any, repo: dict[str, Any], promise: str) -> str:
    """The branch a write-back mount sends to, after every reason to refuse it."""
    branch = str(spec.get("ref") or "")
    if repo.get("kind") != "local":
        raise DriverError("validation", "write-back needs a local repository: clone the project (`av clone`) and mount that")
    if promise == guarantee.OFFLINE:
        raise DriverError("validation", "--mode writeback cannot be combined with --guarantee offline")
    if spec.get("checkpoints") or spec.get("diff") or spec.get("all_versions") or spec.get("layout"):
        raise DriverError("validation", "--mode writeback shows one branch: not with --checkpoints, --diff, --all-versions or --layout")
    followed = repository.follow(branch) if branch else None
    if followed is None or followed.local is None:
        raise DriverError("validation", "--mode writeback needs --ref with a branch name")
    if branch == repository.current_branch():
        raise DriverError("validation", f"'{branch}' is checked out in this repository: choose another branch")
    protected = branch in checkpoints.PROTECTED
    if protected and not spec.get("allow_protected"):
        raise DriverError("access_denied", f"'{branch}' is protected: write-back to it needs --allow-protected")
    try:
        rules = repository.driver_policy()
    except storage.StorageError:
        if protected:
            raise DriverError("access_denied", "the registry cannot be asked whether the company allows this") from None
        rules = {}
    if rules:
        modes = rules.get("modes")
        if modes is not None and "writeback" not in modes:
            raise DriverError("access_denied", "your company's rules do not allow write-back")
        if protected and not rules.get("protected_writeback"):
            raise DriverError("access_denied", f"your company's rules do not allow write-back to '{branch}'")
    frozen, reason = repository.frozen()
    if frozen:
        raise DriverError("validation", f"the project is frozen ({reason or 'no reason given'})")
    return branch


def _own_branch(prefix: str, record: dict[str, Any]) -> str:
    """The branch a mount commits to when none is named. Flat, like every branch of a repository."""
    named = str(record.get("name") or record["id"])
    return prefix + "-" + ("".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in named).strip("-") or "mount")


def is_admin() -> bool:
    if sys.platform == "win32":
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    return os.geteuid() == 0


def refuse_system(spec: dict[str, Any], adapter: Adapter) -> None:
    """A system-wide mount is readable by every user of the computer: an administrator's choice, and never writable."""
    if not spec.get("system"):
        return
    if spec.get("mode", "read-only") != "read-only" or spec.get("checkpoints"):
        raise DriverError("validation", "a system-wide mount is read-only: every user of this computer could write into it otherwise")
    if adapter.name in ("projfs", "kernel"):
        raise DriverError("mount_failed", f"{adapter.name} mounts cannot be shown to other users: use the default adapter")
    if not is_admin():
        raise DriverError("access_denied", "--system needs an administrator. Stop a runtime started without those rights "
                                           "(av driver stop), then mount from an elevated terminal or with sudo")


INDEX_AFTER = 1.0  # seconds: the mount call has answered by then; building the index holds the interpreter lock


def _index_later(leaving: threading.Event, *index: Any) -> None:
    """Writes a mount index shortly after the mount is up, or at once when it is taken down before that."""
    leaving.wait(INDEX_AFTER)
    indexcache.save(*index)


def _with_neighbours(objects: Any, repository: Any, commit: str) -> Any:
    """Other nodes of a cluster, then the fabric group, in front of the source. Imported only where one of the two can apply:
    they bring certificates and TLS with them, which an idle runtime has no use for."""
    if os.environ.get("AV_PEER_CLUSTER"):
        from av_driver.peer import cluster

        objects = cluster.around(objects, repository, commit)
    if "fabric" in state_mod.load()["modules"]:
        from av_driver.fabric import client as fabric

        objects = fabric.around(objects, repository.project_id, commit)
    return objects


class Mounted:
    def __init__(self, record: dict[str, Any], host: MountHost, engine: Engine, cache: Cache, repository: Any, adapter: Adapter) -> None:
        self.record, self.host, self.engine, self.cache, self.repository, self.adapter = record, host, engine, cache, repository, adapter
        self.local_root: str | None = None
        self.spec: dict[str, Any] | None = None  # in memory only: it can hold credentials
        self.on_close: Callable[[], None] = lambda: None
        self.close_cache: Callable[[], None] = cache.close
        self.limit_scope = ""  # the reader that carries this mount's own cache cap
        self.committer: Any = None
        self.workload = ""
        self.predicted: list[str] = []
        self.thread: threading.Thread | None = None
        self.indexer: threading.Thread | None = None  # writes the mount index for the next mount of this version
        self.leaving = threading.Event()  # set when the mount is being taken down
        self.error: BaseException | None = None
        self.ready = threading.Event()
        self.abandoned = False  # given up on while still coming up: it is taken down the moment it arrives
        self.normal: tuple[int, int] | None = None  # (read-ahead, memory cache) while quiet mode lowers them


def _holders(host: Any) -> str:
    """" by editor.exe (pid 41)", or nothing where the system does not say who."""
    by = ", ".join(programs.name_of(pid) for pid in host.open_programs())
    return f" by {by}" if by else ""


CLOSE_LAG = 2.0  # Linux tells a filesystem about a close only after the program's close() has returned


def _still_open(host: Any) -> int:
    """Open files, once closes that are still on their way had a moment to arrive."""
    end = time.monotonic() + CLOSE_LAG
    while (count := host.open_count()) and time.monotonic() < end:
        time.sleep(0.02)
    return count


class MountManager:
    def __init__(self, adapter: Adapter | None = None, wait: float = 20.0) -> None:
        self._adapter, self._wait = adapter, wait
        self._lock = threading.Lock()
        self._mounted: dict[str, Mounted] = {}
        self._leaving: set[str] = set()
        self._claimed: list[tuple[str, str | None]] = []  # (folder, name) of mounts being made right now
        self._retired: dict[str, float] = {}  # counters of mounts that ended, so that no total ever goes down
        self.quiet = False

    def set_quiet(self, quiet: bool) -> None:
        """Quiet mode: no fetching ahead, no memory cache, uploads wait. Reads and the user's own commands go on."""
        self.quiet = quiet
        for mounted in list(self._mounted.values()):
            self._quieten(mounted)

    def _quieten(self, mounted: Mounted) -> None:
        ahead = getattr(mounted.host, "readahead", None)  # a data folder's host has neither of the two
        memory = getattr(getattr(mounted.host, "service", None), "memory", None)
        if self.quiet and mounted.normal is None:
            mounted.normal = (ahead.budget if ahead else 0, memory.budget if memory else 0)
            prefetch, held, _idle = storage.quiet_limits(True, *mounted.normal, 0, 1)
        elif not self.quiet and mounted.normal is not None:
            (prefetch, held), mounted.normal = mounted.normal, None
        else:
            return
        if ahead:
            ahead.budget = prefetch
        if memory:
            memory.budget = held
            if not held:
                memory.clear()
        if mounted.committer is not None:
            mounted.committer.paused = self.quiet

    def responsive(self, timeout: float = 1.0) -> int | None:
        """The number of mounts, or None when the mount table cannot be locked (something is stuck while holding it)."""
        if not self._lock.acquire(timeout=timeout):
            return None
        try:
            return len(self._mounted)
        finally:
            self._lock.release()

    def count(self) -> int:
        with self._lock:
            return len(self._mounted)

    def mount(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Claims the folder and name first: a mount takes a while, and a second request for either must not slip in."""
        claim = (os.path.normcase(os.path.abspath(str(spec["path"]))), spec.get("name"))
        with self._lock:
            if any(claim[0] == path or (claim[1] and claim[1] == name) for path, name in self._claimed):
                raise DriverError("name_conflict", f"{claim[1] or spec['path']} is already being mounted")
            self._claimed.append(claim)
        try:
            return self._mount(spec)
        finally:
            with self._lock:
                self._claimed.remove(claim)

    def _mount(self, spec: dict[str, Any]) -> dict[str, Any]:
        if spec.get("source"):
            from av_driver.lake import mounting

            return mounting.mount(self, spec)
        path = str(spec["path"])
        repo = spec["repo"]
        self._not_over_own_mount(path, spec.get("name"))
        problem = mountpoint.problem(path, repo.get("root") if repo.get("kind") == "local" else None)
        if problem:
            raise DriverError("mountpoint_invalid", problem)
        mode = spec.get("mode", "read-only")
        if mode != "read-only" or spec.get("checkpoints"):
            safemode.require("write", "an editable mount")
        if mode not in ("read-only", "overlay", "writeback"):
            raise DriverError("mount_failed", f"mode {mode} is not available in this build")
        sync = bool(spec.get("sync"))
        if sync and mode != "writeback":
            raise DriverError("validation", "--sync belongs to --mode writeback")
        promise = str(spec.get("guarantee") or guarantee.ON_DEMAND)
        if promise not in guarantee.MODES:
            raise DriverError("validation", f"--guarantee is one of {', '.join(guarantee.MODES)}")
        if not guarantee.may_fetch(promise) and repo.get("kind") != "local":
            raise DriverError("unavailable_offline", "an offline mount needs a local repository: `av clone` or `av fetch` first")
        if promise == guarantee.COMPLETE and spec.get("all_versions"):
            raise DriverError("validation", "--guarantee complete needs one version, not --all-versions")
        adapter = self._adapter or default_adapter(spec.get("adapter"))
        if adapter is None:
            raise DriverError("driver_required", "no filesystem driver is installed. Install it with: av driver install --filesystem")
        if mode != "read-only" and not getattr(adapter, "writable", True):
            raise DriverError("mount_failed", f"{adapter.name} mounts are read-only: use the default adapter for an overlay")
        if adapter.name == "kernel":
            safemode.require("kernel", "the kernel path")
        refuse_system(spec, adapter)
        with self._lock:
            if any(m.record["path"] == path or (spec.get("name") and m.record.get("name") == spec["name"]) for m in self._mounted.values()):
                raise DriverError("name_conflict", f"{spec.get('name') or path} is already mounted")
        repository, scope = open_repo(repo)
        branch = spec.get("checkpoints")
        if branch:
            if repo.get("kind") != "local":
                raise DriverError("validation", "a checkpoint folder needs a local repository")
            problem = checkpoints.refusal(repository, str(branch))
            if problem:
                raise DriverError("validation", problem)
            mode = "overlay"
            if not getattr(adapter, "writable", True):
                raise DriverError("mount_failed", f"{adapter.name} mounts are read-only: use the default adapter for checkpoints")
        back = None
        if mode == "writeback":
            back = _writeback_branch(spec, repository, repo, promise)
            if not getattr(adapter, "writable", True):  # pragma: no cover - refused above
                raise DriverError("mount_failed", f"{adapter.name} mounts are read-only")
        compared = spec.get("diff")
        if compared and (mode != "read-only" or spec.get("layout") or spec.get("all_versions") or spec.get("checkpoints")):
            raise DriverError("validation", "--diff shows two versions, read-only: not with another kind of mount")
        every = bool(spec.get("all_versions"))
        if every and mode != "read-only":
            raise DriverError("mount_failed", "a mount of every version is read-only")
        layout = spec.get("layout")
        if layout and (every or branch):
            raise DriverError("validation", "--layout shows one version: not together with --all-versions or --checkpoints")
        system, rename = getattr(adapter, "naming", "posix"), bool(spec.get("rename_conflicts"))
        ref = "all versions" if every else spec.get("ref") or "HEAD"
        if spec.get("archives") and (mode != "read-only" or every or layout):
            raise DriverError("validation", "--archives needs a read-only mount of one version")
        if back:
            ref = back
        if branch:
            ref = str(branch) if str(branch) in repository.branches() else spec.get("ref") or "HEAD"
        snapshot, renamed = None, 0
        made: dict[str, bytes] = {}
        indexable = indexcache.usable(every=every, compared=compared, layout=layout, branch=branch, back=back, mode=mode,
                                      on_demand=promise == guarantee.ON_DEMAND)
        indexed, from_index = None, ""  # the tree of a mount index and the object it is mapped from
        if not every:
            allowed = bool(spec.get("allow_unverified_commit"))

            def pinned(name: str) -> Any:
                with without_collecting():
                    return (repository.resolve(name, allow_unverified=allowed) if repo.get("kind") == "remote"
                            else repository.resolve(name))

            if compared:
                arranged = difftree.build(str(compared), pinned)
                snapshot, made, ref = arranged.snapshot, arranged.made, str(compared)
            elif indexable:
                commit = repository.commit_of(ref)
                found = indexcache.load(commit, scope, ref, system) if repository.has_commit(commit) else None
                if found is not None:
                    snapshot, indexed, from_index = found
                else:
                    snapshot = replace(pinned(commit), requested=ref)
            else:
                snapshot = pinned(ref)
            if repo.get("kind") == "remote" and not guarantee.accepts_commit(promise, snapshot.verified, allowed):
                raise DriverError("integrity_failed", f"commit {snapshot.commit[:12]} cannot be verified: not with --guarantee {promise}")
            if repo.get("kind") == "local" and promise in (guarantee.STRICT, guarantee.COMPLETE) and not snapshot.verified:
                raise DriverError("integrity_failed", f"commit {snapshot.commit[:12]} cannot be verified: not with --guarantee {promise}")
            if layout:
                name = spec.get("layout_name") or Path(repo.get("root") or repo.get("project") or "model").name
                arranged = layouts.arrange(snapshot, str(layout), str(name), path)
                snapshot, made = arranged.snapshot, arranged.made
            if indexed is None:  # an index is only used by a system it was saved for
                with without_collecting():
                    snapshot, renamed = _showable(snapshot, system, rename, mode)
        company = company_rules(repository, mode, "" if snapshot is None else snapshot.commit) if repo.get("kind") == "remote" else {}
        config = config_mod.load()
        limits, settings = config_mod.effective_limits(config), config_mod.effective_settings(config)
        mount_id = uuid.uuid4().hex[:12]
        cache, close_cache = open_area(mount_id, budget_bytes=int(policy.limit(int(limits["disk_cache_gb"] * 2**30),
                      None if company.get("cache_gb") is None else int(company["cache_gb"] * 2**30)) or 0),
                      verify=guarantee.verify_level(promise, config_mod.repeat_check(config)[0]),
                      min_free_bytes=int(limits.get("min_free_gb", 0) * 2**30))
        cache_bytes, rate = workloads.mount_limits(spec.get("workload"), spec.get("cache_limit"), spec.get("bandwidth"),
                                                   limits.get("bandwidth_mbps"))
        if company.get("bandwidth_mbps") is not None:
            rate = policy.limit(None if rate is None else int(rate), int(company["bandwidth_mbps"] * 125_000))
        reader = scope
        if cache_bytes is not None:  # its own reader, so the cap counts only what this mount or workload reads
            scope = f"{scope}{ROLLING}{spec.get('workload') or mount_id}"
            cache.set_quota(scope, cache_bytes)
        objects = source_of(repository, guarantee.may_fetch(promise))
        if snapshot is not None and guarantee.may_fetch(promise):
            objects = _with_neighbours(objects, repository, snapshot.commit)
        engine = Engine(objects, cache.partial_dir(), workers=config_mod.engine_workers(limits), inflight_bytes=int(limits["inflight_mb"]) << 20,
                        bytes_per_second=rate, decoders=pools.decoders(limits),
                        total=limiter.total(limits.get("bandwidth_mbps")))
        if settings["cpu.affinity"]:
            engine.placement = Placement(topology.detect())
        strict = promise == guarantee.STRICT  # checked on every open: nothing answered from memory, no partial pieces
        memory = None if strict else MemoryCache(int(limits["memory_cache_mb"]) << 20)
        service = ObjectService(cache, engine, scope, memory)
        ranged = None if strict else RangedReader(service, objects, memory)
        for digest, content in made.items():  # the small files of a layout live in the cache for as long as the mount does
            handle, made_file = tempfile.mkstemp(dir=cache.partial_dir())
            with os.fdopen(handle, "wb") as out:
                out.write(content)
            cache.pin(f"layout-{mount_id}", digest)
            cache.adopt(Path(made_file), digest, scope, move=True)
        host: MountHost
        if every:
            host = HistoryHost(repository, service, ranged, fold_case=system == "windows",
                               prepare=lambda found: _showable(found, system, rename, "read-only")[0])
        elif snapshot is None:  # pragma: no cover - only the all-versions mount has none
            raise DriverError("mount_failed", "no version to mount")
        elif mode in ("overlay", "writeback"):
            folder = str(spec.get("name") or mount_id)
            temporary = bool(spec.get("temporary")) and not (branch or back)
            if branch:  # one folder per repository and branch, so files that are still waiting come back
                folder = "checkpoints-" + hashlib.sha256(f"{repo['root']}|{branch}".encode()).hexdigest()[:16]
            if back:
                folder = "writeback-" + hashlib.sha256(f"{repo['root']}|{back}".encode()).hexdigest()[:16]
            root = driver_home() / "overlays" / folder
            if not (spec.get("name") or branch or back or temporary):
                root = folder_for(root.parent, str(spec["path"]), "|".join(str(repo.get(k) or "") for k in ("root", "url", "project")), mount_id)
            base = None
            if nativecore.core() is not None and not (renamed or branch or back or layout or compared):
                saved = indexcache.load(snapshot.commit, reader, ref, system)
                if saved is None:
                    base = nativehost.index_tree(snapshot)
                else:
                    base, from_index = saved[1], saved[2]
            if base is None:
                host = Overlay(snapshot, service, root, ranged, temporary=temporary, adopt=bool(branch or back))
            else:
                host = nativehost.NativeOverlay(nativecore.core(), base, snapshot, service, root, ranged, temporary=temporary)
        else:
            with without_collecting():
                host = nativehost.plain_host(snapshot, service, ranged, indexed, indexable and not renamed)
        host.every_open = strict
        host.wants_passthrough = settings["fs.passthrough"] or os.environ.get("AV_DRIVER_PASSTHROUGH") == "1"
        absent: list[str] = []
        if snapshot is not None and promise == guarantee.OFFLINE:
            pieces = {p.digest for entry in snapshot.files.values() for p in entry.pieces}
            present = {d for d in pieces if d in made or objects.has(d)}
            absent = guarantee.missing(((name, [p.digest for p in entry.pieces]) for name, entry in sorted(snapshot.files.items())), present)
        if snapshot is not None and promise == guarantee.COMPLETE:
            try:
                _hold(snapshot, service, f"complete-{mount_id}")
            except BaseException:
                engine.close()
                cache.unpin(f"complete-{mount_id}")
                cache.unpin(f"layout-{mount_id}")
                close_cache()
                raise
        if ((settings["cache.hot_copies"] or config["profile"] == "performance") and promise != guarantee.STRICT and not self.quiet
                and not safemode.active()):
            host.hot = HotCopies(cache, scope)
            host.hot.enabled = True
        if spec.get("archives"):
            opened = host
            host.archives = Archives(
                lambda entry, offset, length: read_entry(entry, opened.service, opened.ranged, offset, length),
                lambda entry: (opened.ranged.stored_index(entry.hash, entry.size, entry.blocks, "archive") if entry.blocks and opened.ranged else None)
                or saved_index(entry.hash))
        record = {"id": mount_id, "path": os.path.abspath(path), "name": spec.get("name"), "labels": spec.get("labels") or [],
                  "repo": repo.get("root") or repo.get("url"), "project": repo.get("project"), "ref": ref,
                  "commit": host.snapshot.commit, "mode": mode, "adapter": adapter.name, "renamed": renamed,
                  "limits": list(getattr(adapter, "limits", ())), "started": time.time(), "runtime": os.getpid()}
        if layout:
            record["layout"] = layout
        if promise != guarantee.ON_DEMAND:
            record["guarantee"] = promise
        if absent:
            record["missing"], record["missing_files"] = len(absent), absent[:100]
        if company.get("audit_mounts"):
            record["audited"] = True
        host.receipt = Receipt(receipt_path(mount_id), {"mount": mount_id, "repository": record["repo"], "project": record["project"],
                                                        "ref": ref, "commit": record["commit"], "name": record["name"],
                                                        "labels": record["labels"], "workload": spec.get("workload"),
                                                        "started": record["started"]})
        if spec.get("shared") or spec.get("system"):  # read by other users: containers, or everyone with --system
            host.shared = True
        mounted = Mounted(record, host, engine, cache, repository, adapter)
        mounted.close_cache = close_cache
        if from_index:
            cache.pin(indexcache.pin_name(mount_id), from_index, indexcache.PIN_SECONDS)  # not evicted while mounted
        workload = workloads.load().get(spec.get("workload") or "", {})
        budget = 0 if self.quiet else int(limits.get("prefetch_mb", 0)) << 20
        if not every and not safemode.active():
            host.readahead = ReadAhead(host.snapshot, service, budget, workload.get("pattern"), workload.get("shards"))
            host.trace = learn.Trace()
            mounted.workload = f"{record['repo']}|{record['project'] or ''}|{spec.get('workload') or ''}"
            if not workload.get("pattern"):  # a named pattern wins over what was learned
                mounted.predicted, ahead = learn.plan(mounted.workload, host.snapshot, budget)
                service.warm(ahead, admission.READAHEAD)
        mounted.limit_scope = scope if cache_bytes is not None else ""
        mounted.local_root = repo.get("root") if repo.get("kind") == "local" else spec.get("into")

        self.serve(mounted)
        if indexable and indexed is None and not renamed:  # written after the mount is up: the first one does not wait for it
            mounted.indexer = threading.Thread(target=_index_later, args=(mounted.leaving, cache, snapshot, host.tree, reader, system),
                                               name=f"avix-{mount_id}", daemon=True)
            mounted.indexer.start()
        if sys.platform == "win32" and promise == guarantee.COMPLETE and snapshot is not None and not getattr(host, "writable", False):
            self._kernel_filter(mounted)
        if record.get("audited"):
            report(repository, "mount", record)
        if branch:
            assert isinstance(host, Overlay)
            settle = float(spec["settle"]) if spec.get("settle") is not None else checkpoints.SETTLE_SECONDS

            def committed(commit: str) -> None:
                record.update(commit=commit, ref=str(branch))
                update_records(lambda r: r.get("id") != record["id"], record)

            mounted.committer = checkpoints.Committer(host, str(repo["root"]), str(branch), settle, committed)
            record["checkpoints"] = str(branch)
            mounted.committer.start()
        if back:
            assert isinstance(host, Overlay)

            def sent(commit: str, onto: str) -> None:
                record.update(commit=commit, ref=onto, writeback=onto)
                update_records(lambda r: r.get("id") != record["id"], record)

            unsent = spec.get("unsent_limit")
            mounted.committer = writeback.Writer(
                host, str(repo["root"]), back, name=str(spec.get("name") or os.path.basename(record["path"])), sync=sync,
                settle=float(spec["settle"]) if spec.get("settle") is not None else writeback.SETTLE_SECONDS,
                limit=workloads.amount(unsent, "--unsent-limit") if unsent else writeback.UNSENT_LIMIT, changed=sent)
            record["writeback"] = back
            mounted.committer.start()
        if repo.get("kind") == "local":
            repair.remember(str(repo["root"]))
        mounted.spec = dict(spec)
        return self.listed(record)

    def _kernel_filter(self, mounted: Mounted) -> None:
        """Windows with avfltr.sys loaded: files of a complete, read-only version open straight from their copies."""
        connection = kernel_windows.Filter.connect() if safemode.allows("kernel") else None
        if connection is None:
            return
        try:
            copies = KernelAdapter()._copies(mounted.host, f"complete-{mounted.record['id']}")
            kernel_windows.offer(connection, mounted.record["path"], copies)
        except (DriverError, OSError) as error:
            log.warning("kernel filter: %s", error)  # the mount works without it
        earlier = mounted.on_close

        def close() -> None:
            connection.close()
            earlier()

        mounted.on_close = close

    def serve(self, mounted: Mounted) -> None:
        """Starts the adapter's thread and returns once the folder is there, or raises after taking everything down."""
        record, path = mounted.record, mounted.record["path"]

        def up() -> None:
            with self._lock:
                mounted.ready.set()
                late = mounted.abandoned
            if late:  # from another thread: this one is the filesystem driver's own
                threading.Thread(target=mounted.adapter.unmount, args=(path,), daemon=True).start()

        def run() -> None:
            try:
                mounted.adapter.serve(mounted.host, path, up)
            except BaseException as exc:  # reported to the caller waiting below, or logged if the mount was already up
                mounted.error = exc
            finally:
                mounted.ready.set()
                self._forget(record["id"], mounted)

        try:
            made = mountpoint.prepare(path)
        except OSError as exc:
            self._cleanup(mounted)
            raise DriverError("mountpoint_invalid", f"cannot create {path}: {exc}") from exc
        mounted.thread = threading.Thread(target=run, name=f"avfs-{record['id']}", daemon=True)
        with self._lock:
            self._mounted[record["id"]] = mounted
        mounted.thread.start()
        mounted.ready.wait(self._wait)
        if mounted.error is not None or not mounted.thread.is_alive():
            self._cleanup(mounted)
            if made:
                with contextlib.suppress(OSError):
                    os.rmdir(path)
            raise DriverError("mount_failed", f"could not mount {path}: {mounted.error or 'the adapter ended at once'}")
        with self._lock:
            mounted.abandoned = not mounted.ready.is_set()
        if mounted.abandoned:
            self.unmount(record["id"])
            raise DriverError("mount_failed", f"{path} did not become ready in {self._wait:.0f}s")

    def listed(self, record: dict[str, Any]) -> dict[str, Any]:
        update_records(lambda r: r["path"] != record["path"], record)
        return record

    def _not_over_own_mount(self, path: str, name: str | None = None) -> None:
        """Must run before anything looks into `path`: listing a folder this process serves stalls every request it has."""
        wanted = os.path.normcase(os.path.abspath(path))
        with self._lock:
            for mounted in self._mounted.values():
                held = os.path.normcase(os.path.abspath(mounted.record["path"]))
                if wanted == held or (name and mounted.record.get("name") == name):
                    raise DriverError("name_conflict", f"{name or path} is already mounted")
                if wanted.startswith(held + os.sep):
                    raise DriverError("mountpoint_invalid", f"{path} is inside the mount at {mounted.record['path']}")

    def refusals(self, spec: dict[str, Any]) -> Adapter:
        """What every kind of mount checks first; returns the adapter that will serve it."""
        adapter = self._adapter or default_adapter(spec.get("adapter"))
        if adapter is None:
            raise DriverError("driver_required", "no filesystem driver is installed. Install it with: av driver install --filesystem")
        if spec.get("mode", "read-only") != "read-only" and not getattr(adapter, "writable", True):
            raise DriverError("mount_failed", f"{adapter.name} mounts are read-only: use the default adapter for an overlay")
        refuse_system(spec, adapter)
        with self._lock:
            if any(m.record["path"] == str(spec["path"]) or (spec.get("name") and m.record.get("name") == spec["name"])
                   for m in self._mounted.values()):
                raise DriverError("name_conflict", f"{spec.get('name') or spec['path']} is already mounted")
        return adapter

    def refresh(self, key: str) -> dict[str, Any]:
        """The ref or listing is looked up again: the folder is taken down and put back, so nothing changes under an open file."""
        mounted = self._find(key)
        if count := _still_open(mounted.host):
            raise DriverError("validation", f"{count} file(s) are open in {mounted.record['path']}{_holders(mounted.host)}: "
                                            "close them first")
        if isinstance(mounted.host, Overlay) and mounted.host.dirty() and mounted.committer is None:
            raise DriverError("validation", "the folder has changes: commit or discard them before refreshing")
        if mounted.spec is None:  # pragma: no cover - every mount made by this manager keeps its spec
            raise DriverError("validation", "this mount cannot be refreshed")
        spec, before = mounted.spec, mounted.record["commit"]
        held = [piece.digest for entry in mounted.host.snapshot.files.values() for piece in entry.pieces]
        self.unmount(mounted.record["id"])
        record = self.mount(spec)
        new = [piece.digest for entry in self._find(record["id"]).host.snapshot.files.values() for piece in entry.pieces]
        return {**record, "previous_commit": before, "changed_pieces": len(refresh_rule.to_fetch(held, new))}

    def _find(self, key: str) -> Mounted:
        with self._lock:
            path = os.path.abspath(key)
            for mounted in self._mounted.values():
                r = mounted.record
                if key in (r["id"], r.get("name"), r["path"]) or path == r["path"]:
                    return mounted
        raise DriverError("not_found", f"nothing is mounted as {key}")

    def record(self, key: str) -> dict[str, Any]:
        return self._find(key).record

    def sync(self, key: str) -> dict[str, Any]:
        """Commits what is finished and sends it now; says what is left."""
        mounted = self._find(key)
        if mounted.committer is None or not hasattr(mounted.committer, "sync_file"):
            raise DriverError("validation", f"{key} is not a write-back mount")
        mounted.committer.run_once(final=True)
        return dict(mounted.committer.status())

    def renew(self, key: str, credential: str) -> None:
        """A new short-lived credential for a mount of a registry project."""
        self._find(key).repository.renew(credential)

    def unmount(self, key: str, *, discard: bool = False, deadline: float = 10.0) -> dict[str, Any]:
        mounted = self._find(key)
        with self._lock:  # one caller takes a mount down; the cleanup closes what a second one would use
            if mounted.record["id"] in self._leaving or mounted.record["id"] not in self._mounted:
                raise DriverError("not_found", f"{key} is being unmounted already")
            self._leaving.add(mounted.record["id"])
        try:
            return self._take_down(mounted, discard, deadline)
        finally:
            with self._lock:
                self._leaving.discard(mounted.record["id"])

    def _take_down(self, mounted: Mounted, discard: bool, deadline: float) -> dict[str, Any]:
        end = time.time() + deadline
        left: dict[str, Any] = {}
        if mounted.committer is not None:
            mounted.committer.stop(final=not discard)
            if hasattr(mounted.committer, "sync_file"):
                left = mounted.committer.pending()
        faults.point("unmount.before-drain")
        mounted.host.unmount(discard=discard)
        while mounted.host.finish_unmount(time.time() >= end) != 2:  # pragma: no branch - ends by the deadline at the latest
            time.sleep(0.05)
        faults.point("unmount.after-drain")
        mounted.adapter.unmount(mounted.record["path"])
        if mounted.thread is not None:
            mounted.thread.join(deadline)
        self._cleanup(mounted)
        return {**mounted.record, **({"not_sent": left} if left.get("local") or left.get("unsent_commits") else {})}

    def _overlay(self, key: str) -> tuple[Mounted, Overlay]:
        mounted = self._find(key)
        if not isinstance(mounted.host, Overlay):
            raise DriverError("read_only", f"{key} is a read-only mount: only overlays have changes")
        return mounted, mounted.host

    def diff(self, key: str) -> dict[str, list[str]]:
        return self._overlay(key)[1].diff()

    def discard(self, key: str) -> dict[str, Any]:
        mounted, host = self._overlay(key)
        host.discard()
        return mounted.record

    def commit(self, key: str, message: str, branch: str | None = None, push: bool = False, allow_open: bool = False,
               into: str | None = None) -> dict[str, Any]:
        """One commit of the overlay's changes through the single commit writer, then the overlay starts clean on the new
        commit. `into` is the local repository that takes it, for a mount of a registry's project."""
        mounted, host = self._overlay(key)
        if mounted.record.get("layout"):
            raise DriverError("validation", "a layout shows other names than the version has: its changes cannot be committed, only discarded")
        registry = isinstance(mounted.repository, storage.RemoteRepository)
        if into and not registry:
            raise DriverError("validation", "--into is for a mount of a registry's project")
        if not (into or mounted.local_root):
            raise DriverError("validation", "committing a registry's project needs a local repository to hold the commit: add --into FOLDER "
                              "(a clone of the project, or an empty folder)"
                              if mounted.repository is not None else "a data folder has no commits: use `av fs adopt PATH --into REPO`")
        if not allow_open and (count := _still_open(host)):
            raise DriverError("validation", f"{count} file(s) are still open in {mounted.record['path']}{_holders(host)}: "
                                            "close them or use --allow-open")
        sources = host.commit_sources()
        if not sources:
            raise DriverError("validation", "there is nothing to commit")
        target = branch or _own_branch("overlay", mounted.record)
        if into:
            local = storage.repository_beside(into, mounted.repository, host.snapshot.commit)
            mounted.local_root = str(local.root)
        else:
            local = storage.open_repository(mounted.local_root)
        faults.point("commit.before-freeze")
        host.save_point("before commit")
        try:
            result = storage.commit_changes(local, host.snapshot.commit, target, sources, message, push)
        except storage.StorageError as error:
            if error.reason == "branch_moved":
                raise DriverError("branch_moved", str(error)) from error
            raise
        faults.point("commit.after-commit")
        fresh = local.resolve(result.commit)
        trace.committed(local.objects, fresh, sources)
        if registry:
            self._keep_written(mounted, local, fresh, sources)
        faults.point("commit.before-adopt")
        host.rebase(fresh)
        mounted.record.update(commit=result.commit, ref=target)
        update_records(lambda r: r.get("id") != mounted.record["id"], mounted.record)
        return {"commit": result.commit, "branch": target, "base": result.base, "mount": mounted.record["path"]}

    def _keep_written(self, mounted: Mounted, local: Any, fresh: Any, sources: dict[str, Any]) -> None:
        """What was just committed is not on the registry the mount reads from, at least not yet: its objects go into the
        cache and stay there while the folder is mounted."""
        cache, scope = mounted.host.service.cache, mounted.host.service.scope
        for path in sources:
            entry = fresh.files.get(path)
            for piece in entry.pieces if entry is not None else ():
                raw = local.objects.raw_path_or_none(piece.digest)
                if raw is not None:
                    cache.adopt_local(raw, piece.digest, scope)
                elif local.objects.has(piece.digest):  # stored compressed: unpack it first
                    part = local.objects.fetch(piece.digest, cache.partial_dir() / f"{piece.digest}.written")
                    cache.adopt(part, piece.digest, scope, move=True)
                else:
                    continue  # an unchanged piece: the registry has it
                cache.pin(f"written-{mounted.record['id']}", piece.digest)

    def adopt(self, key: str, into: str, message: str, branch: str | None = None, push: bool = False) -> dict[str, Any]:
        """A data folder as it is now becomes one commit of the repository `into`, through the single commit writer. What is
        cached is not downloaded again."""
        mounted = self._find(key)
        if mounted.repository is not None:
            raise DriverError("validation", "adopt is for data folders; a repository mount has `av fs commit`")
        host = mounted.host
        local = storage.open_repository(into)
        target = branch or _own_branch("adopt", mounted.record)
        tip = local.branches().get(target)
        changes: dict[str, Any] = {}
        if tip:
            changes = {name: None for name in local.resolve(tip).files}
        with tempfile.TemporaryDirectory(prefix="adopt-", dir=os.path.join(str(local.root), ".av")) as scratch:
            waiting = [(1, "")]
            count = 0
            while waiting:
                folder, prefix = waiting.pop()
                for name, ino, kind in host.readdir(folder):
                    if kind == "dir":
                        waiting.append((ino, f"{prefix}{name}/"))
                        continue
                    count += 1
                    copy = Path(scratch) / str(count)
                    handle = host.open(ino)
                    try:
                        with open(copy, "wb") as out:
                            offset = 0
                            while data := host.read(handle, offset, 4 << 20):
                                out.write(data)
                                offset += len(data)
                    finally:
                        host.release(handle)
                    changes[prefix + name] = copy
            if not count:
                raise DriverError("validation", "the folder is empty: there is nothing to adopt")
            try:
                result = storage.commit_changes(local, tip, target, changes, message, push)
            except storage.StorageError as error:
                raise DriverError("validation", str(error)) from error
        return {"commit": result.commit, "branch": target, "files": count, "repository": str(local.root)}

    def _editable(self, key: str) -> tuple[Mounted, Overlay]:
        mounted = self._find(key)
        if not isinstance(mounted.host, Overlay):
            raise DriverError("validation", "this mount is read-only: restore points belong to editable folders")
        return mounted, mounted.host

    def restore_points(self, key: str, action: str = "list", number: int = 0) -> dict[str, Any]:
        mounted, host = self._editable(key)
        if action == "create":
            host.save_point("asked for")
        elif action == "restore":
            commit = host.point_commit(number)
            if mounted.repository is None or commit == host.snapshot.commit:
                snapshot = host.snapshot
            else:
                try:
                    snapshot = mounted.repository.resolve(commit)
                except storage.StorageError:  # a commit made from this folder that was not pushed
                    if not mounted.local_root:
                        raise
                    snapshot = storage.open_repository(mounted.local_root).resolve(commit)
            host.restore_point(number, snapshot)
            mounted.record["commit"] = snapshot.commit
            update_records(lambda r: r.get("id") != mounted.record["id"], mounted.record)
        elif action != "list":
            raise DriverError("validation", f"unknown restore point action '{action}'")
        return {"path": mounted.record["path"], "points": host.points()}

    def tick(self, now: float | None = None) -> None:
        """Called by the runtime about once a second: an editable folder that changed gets a restore point every ten minutes."""
        now = time.time() if now is None else now
        for mounted in list(self._mounted.values()):
            if isinstance(mounted.host, Overlay) and now - mounted.host.last_point >= POINT_EVERY:
                try:
                    mounted.host.save_point("automatic")
                except (DriverError, OSError) as error:  # a full disk must not take the mount down
                    mounted.host.last_point = now
                    print(f"restore point for {mounted.record['path']}: {error}", file=sys.stderr)

    def why(self, key: str, file: str) -> dict[str, Any]:
        """Why reading `file` of this mount was slow."""
        mounted = self._find(key)
        entry = mounted.host.snapshot.files.get(file)
        if entry is None and mounted.repository is None:
            node = mounted.host.node(self._ino(mounted, file))
            entry = None if node is None else node.entry
        if entry is None:
            raise DriverError("not_found", f"'{file}' is not a file of that version")
        return explain_mod.explain(entry, mounted.host.times.get(file), list(mounted.engine.recent),
                                   "://" in str(mounted.record.get("repo", "")))

    @staticmethod
    def _ino(mounted: Mounted, file: str) -> int:
        ino = 1
        for part in file.split("/"):
            ino = mounted.host.lookup(ino, part)
        return ino

    def provenance(self, key: str, file: str) -> dict[str, Any]:
        """Where `file` of this mount came from. Looks the name up; reads nothing."""
        mounted = self._find(key)
        return mounted.host.provenance_of(self._ino(mounted, file))

    def hint(self, key: str, pattern: str | None, shards: str | None = None) -> dict[str, Any]:
        """Changes how a running mount fetches ahead."""
        mounted = self._find(key)
        if pattern is not None and pattern not in hints.PATTERNS:
            raise DriverError("validation", f"pattern is one of: {', '.join(hints.PATTERNS)}")
        current = mounted.host.readahead
        if current is None:
            raise DriverError("validation", "this mount does not fetch ahead")
        mounted.host.readahead = ReadAhead(current.snapshot, current.service, current.budget, pattern, shards)
        return {"path": mounted.record["path"], "pattern": pattern, "shards": shards}

    @staticmethod
    def _counters(mounted: Mounted) -> dict[str, float]:
        found = mounted.engine.stats.snapshot()
        service = mounted.host.service
        return {"transfers_finished_total": found["finished"], "transfers_failed_total": found["failed"],
                "transfers_cancelled_total": found["cancelled"], "transfer_retries_total": found["retries"],
                "transfer_seconds_total": found["seconds"], "fetched_bytes_total": found["bytes"],
                "verification_failures_total": found["integrity_failures"], "served_bytes_total": mounted.host.served,
                "cache_hits_total": service.hits, "cache_misses_total": service.misses}

    def totals(self) -> dict[str, float]:
        """What `av driver metrics` shows about mounts. Counters include mounts that have ended."""
        with self._lock:
            active = list(self._mounted.values())
            found = dict(self._retired)
        for mounted in active:
            for name, value in self._counters(mounted).items():
                found[name] = found.get(name, 0) + value
        found.update(mounts=len(active), open_files=sum(m.host.open_count() for m in active),
                     queue_jobs=sum(m.engine.waiting() for m in active))
        return found

    def busy(self) -> bool:
        """Some program has a file of a mount open: background work waits."""
        return any(m.host.open_count() for m in list(self._mounted.values()))

    def unmount_all(self) -> None:
        """Takes every mount down when the runtime ends. Changes that were not committed stay on disk: nothing is discarded."""
        for mounted in list(self._mounted.values()):
            if isinstance(mounted.host, Overlay):
                mounted.host.keeps_changes = True
            try:
                self.unmount(mounted.record["id"])
            except DriverError:
                pass

    def listing(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{**m.record, "open_files": m.host.open_count(), "state": m.host.state,
                     **({"programs": [programs.name_of(pid) for pid in m.host.open_programs()]} if m.host.open_programs() else {}),
                     **({} if m.committer is None else
                        {"writeback_status" if hasattr(m.committer, "sync_file") else "checkpoint_status": m.committer.status()})} for m in self._mounted.values()]

    def _forget(self, mount_id: str, mounted: Mounted) -> None:
        with self._lock:
            self._mounted.pop(mount_id, None)
        update_records(lambda r: r.get("id") != mount_id)

    def receipt(self, key: str) -> dict[str, Any]:
        mounted = self._find(key)
        assert mounted.host.receipt is not None
        mounted.host.receipt.flush()
        return mounted.host.receipt.document()

    def _cleanup(self, mounted: Mounted) -> None:
        if mounted.host.receipt is not None:
            mounted.host.receipt.flush(complete=mounted.error is None)
        self._forget(mounted.record["id"], mounted)
        if mounted.record.get("audited") and mounted.ready.is_set() and mounted.error is None:
            report(mounted.repository, "unmount", mounted.record)
        if mounted.host.trace is not None:
            learn.record(mounted.workload, mounted.host.trace.parts(), mounted.predicted)
            mounted.host.trace = None
        mounted.engine.close()
        mounted.on_close()
        with self._lock:
            for name, value in self._counters(mounted).items():
                self._retired[name] = self._retired.get(name, 0) + value
        mounted.cache.unpin(f"layout-{mounted.record['id']}")
        mounted.cache.unpin(f"complete-{mounted.record['id']}")
        mounted.cache.unpin(f"written-{mounted.record['id']}")
        mounted.leaving.set()
        if mounted.indexer is not None:
            mounted.indexer.join()
        mounted.cache.unpin(indexcache.pin_name(mounted.record["id"]))
        if mounted.limit_scope.endswith(mounted.record["id"]):  # a workload's cap stays with the workload's reader
            mounted.cache.set_quota(mounted.limit_scope, None)
        mounted.close_cache()


def release_stale(adapter: Adapter | None = None) -> list[str]:
    """Takes down the mounts a runtime left behind when it died, so that no program waits on them. Returns their paths. A
    runtime started in the meantime keeps its mounts, also one at the same folder."""
    from av_driver.core.runtime import another_runtime

    records = read_records()
    kept = [record for record in records if another_runtime(int(record.get("runtime") or 0))]
    held = {str(record.get("path", "")) for record in kept}
    released = []
    for record in records:
        if record in kept:
            continue
        point = str(record.get("path", ""))
        if point in held:
            continue
        chosen = adapter or default_adapter(record.get("adapter"))
        if chosen is not None:
            try:
                chosen.unmount(point)
            except (DriverError, OSError) as error:
                print(f"release {point}: {error}", file=sys.stderr)
        released.append(point)
    write_records(kept)
    return released

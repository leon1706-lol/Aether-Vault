"""The object API (`from av_driver import Driver, Mount`): a typed face over `av_driver.api`. Results have `to_dict()` with the
same shape as the command line's JSON. It may be used from several threads: each call opens its own connection."""
from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, TypeVar

from av_driver import api
from av_driver.core import workloads as workloads_mod
from av_driver.core.files import driver_home
from av_sdk import storage

_R = TypeVar("_R", bound="Result")


@dataclass(frozen=True)
class Result:
    """A typed view of a plain answer; what has no field of its own is kept in `extra`."""

    extra: dict[str, Any] = field(default_factory=dict, kw_only=True)

    @classmethod
    def from_dict(cls: type[_R], data: Mapping[str, Any]) -> _R:
        names = {f.name for f in fields(cls)} - {"extra"}
        return cls(**{k: v for k, v in data.items() if k in names}, extra={k: v for k, v in data.items() if k not in names})

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        extra = out.pop("extra")
        return {**out, **extra}


@dataclass(frozen=True)
class MountInfo(Result):
    id: str = ""
    path: str = ""
    name: str | None = None
    repo: str = ""
    ref: str = ""
    commit: str = ""
    mode: str = "read-only"
    adapter: str = ""
    open_files: int = 0


@dataclass(frozen=True)
class CacheStats(Result):
    objects: int = 0
    bytes: int = 0
    budget_bytes: int = 0


@dataclass(frozen=True)
class Workload(Result):
    name: str = ""
    bandwidth_mbps: float | None = None
    cache_gb: float | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class Limits:
    """Limits of the Driver as a whole; None leaves a value as it is."""

    memory_cache_mb: int | None = None
    disk_cache_gb: int | None = None
    workers: int | None = None
    requests: int | None = None
    inflight_mb: int | None = None
    prefetch_mb: int | None = None
    bandwidth_mbps: int | None = None
    min_free_gb: int | None = None


@dataclass(frozen=True)
class Mount:
    """What to mount. Without `path` the Driver makes an empty folder of its own."""

    repo: str = "."
    ref: str = "HEAD"
    mode: str = "read-only"
    path: str | None = None
    name: str | None = None
    workload: str | None = None
    labels: tuple[str, ...] = ()
    cache_limit: str | int | None = None
    bandwidth: str | int | None = None
    layout: str | None = None
    layout_name: str | None = None
    all_versions: bool = False
    checkpoints: str | None = None
    adapter: str | None = None
    allow_unverified_commit: bool = False
    rename_conflicts: bool = False
    temporary: bool = False
    settle: float | None = None
    guarantee: str | None = None
    archives: bool = False
    diff: str | None = None

    def options(self) -> dict[str, Any]:
        out = {f.name: getattr(self, f.name) for f in fields(self) if f.name not in ("path", "repo", "labels")}
        return {**{k: v for k, v in out.items() if v not in (None, False)}, "labels": list(self.labels)}


@dataclass(frozen=True)
class Overlay(Mount):
    """An editable mount: changes stay in the overlay until they are committed or discarded."""

    mode: str = "overlay"


class Filesystem:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mine: dict[str, str | None] = {}  # mounted path -> the folder made for it

    def mount(self, mount: Mount) -> str:
        """Mounts and returns the folder."""
        made = None
        path = mount.path
        if path is None:
            made = str(driver_home() / "mnt" / uuid.uuid4().hex[:12])
            Path(made).mkdir(parents=True)
            path = made
        local = None if "://" in mount.repo else mount.repo
        spec = (lambda: storage.remote_spec(mount.repo)) if "://" in mount.repo else None
        try:
            record = api.mount(os.path.abspath(path), local, repo=mount.repo, repo_spec=spec, **mount.options())
        except BaseException:
            _remove_empty(made)
            raise
        with self._lock:
            self._mine[str(record["path"])] = made
        return str(record["path"])

    def unmount(self, target: str, discard: bool = False) -> MountInfo:
        done = MountInfo.from_dict(api.unmount(target, discard))
        with self._lock:
            made = self._mine.pop(done.path, None)
        _remove_empty(made)
        return done

    def mounts(self) -> list[MountInfo]:
        return [MountInfo.from_dict(m) for m in api.mounts()]

    def diff(self, target: str) -> dict[str, list[str]]:
        return api.overlay_diff(target)

    def commit(self, target: str, message: str, branch: str | None = None, push: bool = False,
               into: str | None = None) -> dict[str, Any]:
        return api.overlay_commit(target, message, branch, push, into=into)

    def discard(self, target: str) -> dict[str, Any]:
        return api.overlay_discard(target)

    def _close(self) -> None:
        with self._lock:
            mine = list(self._mine)
        for path in mine:
            try:
                self.unmount(path)
            except storage.StorageError as error:
                if getattr(error, "reason", "") != "not_found":  # unmounted by someone else is fine
                    raise
                with self._lock:
                    _remove_empty(self._mine.pop(path, None))


def _remove_empty(path: str | None) -> None:
    if path:
        try:
            os.rmdir(path)
        except OSError:
            pass  # not empty or in use: it is left for the user


class CacheControl:
    def stats(self) -> CacheStats:
        return CacheStats.from_dict(api.cache_stats())

    def clear(self) -> dict[str, Any]:
        return api.cache_clear()

    def verify(self) -> dict[str, Any]:
        return api.cache_verify()

    def warm(self, repo: str = ".", ref: str = "HEAD", paths: list[str] | None = None, layers: list[str] | None = None,
             archives: bool = False) -> dict[str, Any]:
        repository = storage.open_repository(repo)
        return api.cache_warm(repository, f"local:{repository.root}", ref, paths, layers, archives)

    def pin(self, name: str, digests: list[str], unpin: bool = False) -> dict[str, Any]:
        return api.cache_pin(name, digests, unpin)

    def quota(self, scope: str, size: int | None = None, remove: bool = False) -> dict[str, Any]:
        return api.cache_quota(scope, size, remove)


class Workloads:
    def register(self, name: str, *, bandwidth_mbps: float | None = None, cache_gb: float | None = None,
                 pattern: str | None = None) -> Workload:
        return Workload.from_dict(workloads_mod.register(name, bandwidth_mbps=bandwidth_mbps, cache_gb=cache_gb, pattern=pattern))

    def list(self) -> list[Workload]:
        return [Workload.from_dict(w) for w in workloads_mod.listing()]

    def limits(self, name: str, **changes: Any) -> Workload:
        row = workloads_mod.set_limits(name, **changes) if changes else workloads_mod.get(name)
        return Workload.from_dict(row)

    def remove(self, name: str) -> None:
        workloads_mod.remove(name)


class Driver:
    """`with Driver.open() as driver:` — closing takes down the mounts this object made."""

    def __init__(self) -> None:
        self.fs, self.cache, self.workloads = Filesystem(), CacheControl(), Workloads()

    @classmethod
    def open(cls) -> Driver:
        return cls()

    def address(self, url: str, *, repo: str | None = None, require_pinned: bool = False) -> Any:
        """What an `av://` address names, read without a mount: `with driver.address(url) as found: found.read()`."""
        return api.open_address(url, repo, None, require_pinned)

    def status(self) -> dict[str, Any]:
        return api.status()

    def capabilities(self) -> dict[str, Any]:
        return api.capabilities()

    def doctor(self, fix: bool = False) -> dict[str, Any]:
        return api.doctor(fix=fix)

    def configure(self, limits: Limits | None = None, profile: str | None = None) -> dict[str, Any]:
        sets = {k: str(v) for k, v in asdict(limits).items() if v is not None} if limits else {}
        return api.configure(profile=profile, sets=sets or None)

    def start(self) -> dict[str, Any]:
        return api.start()

    def stop(self) -> dict[str, Any]:
        return api.stop()

    def close(self) -> None:
        self.fs._close()

    def __enter__(self) -> Driver:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

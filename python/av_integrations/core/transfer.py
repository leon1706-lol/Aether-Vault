"""Downloads that resume, are hashed while they arrive, and stop for a full disk, a cancel or a rate limit."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from av_plugin_sdk.errors import Cancelled, Damaged, PluginError

CHUNK = 1024 * 1024
RESERVE = 512 * 1024 * 1024  # left free on the disk
ALGORITHMS = ("sha256", "sha1", "md5")
BY_DRIVER = 64 * CHUNK  # from this size AV Driver's engine asks for several ranges at once


def stream_digest(reader: BinaryIO, algorithm: str = "sha256") -> str:
    """The digest of what is left to read; a file on disk goes through `core.hash_file_safe` instead."""
    digest = hashlib.new(algorithm, usedforsecurity=False)
    for block in iter(lambda: reader.read(CHUNK), b""):
        digest.update(block)
    return digest.hexdigest()


class DiskFull(PluginError):
    code = "failed"
    next_step = "Free some space, then continue with `av migrate resume`."


@dataclass(frozen=True)
class Job:
    target: Path
    open: Callable[[int], BinaryIO]  # reads from an offset
    size: int | None = None
    hashes: dict[str, str] = field(default_factory=dict)
    scope: str = ""  # who may read the file again from AV Driver's cache: one name for each source


@dataclass(frozen=True)
class Done:
    job: Job
    sha256: str
    size: int
    checked: bool  # against a hash the source states
    error: PluginError | None = None


class Throttle:
    """At most `rate` bytes a second over all workers; 0 is unlimited."""

    def __init__(self, rate: float = 0, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.rate, self.clock, self.sleep = rate, clock, sleep
        self._free_at = 0.0
        self._lock = threading.Lock()

    def take(self, amount: int) -> None:
        if self.rate <= 0:
            return
        with self._lock:
            now = self.clock()
            start = max(now, self._free_at)
            self._free_at = start + amount / self.rate
        if start > now:
            self.sleep(start - now)


def spare_workers(asked: int) -> int:
    """Fewer parallel copies while the processor is busy; as asked where the system reports no load (Windows)."""
    load = getattr(os, "getloadavg", None)
    if load is None:
        return asked
    return max(1, min(asked, (os.cpu_count() or 1) - int(load()[0])))


def need_space(folder: Path, amount: int, reserve: int = RESERVE) -> None:
    free = shutil.disk_usage(folder).free
    if free < amount + reserve:
        raise DiskFull(f"{amount} bytes are needed in {folder}, {max(free - reserve, 0)} are free")


def driver_on() -> bool:
    """Whether AV Driver is installed with its transfer module switched on."""
    if importlib.util.find_spec("av_driver") is None:
        return False
    from av_driver.core import state

    return "io" in state.load()["modules"]


def driver_cache() -> Any:
    """AV Driver's disk cache when its cache module is on, else None."""
    from av_driver import api
    from av_driver.core import state

    return api.open_cache() if "cache" in state.load()["modules"] else None


def _from_cache(job: Job, sha256: str, size: int) -> Done | None:
    """A file this source delivered before. The cache only hands it to the same scope, and only with the right bytes."""
    cache = driver_cache() if job.scope else None
    if cache is None:
        return None
    try:
        lease = cache.open(job.scope, sha256)
        if lease is None:
            return None
        with lease:
            part = job.target.with_name(job.target.name + ".part")
            shutil.copyfile(lease.path, part)
            os.replace(part, job.target)
        return Done(job, sha256, size, True)
    finally:
        cache.close()


def _keep(job: Job, sha256: str) -> None:
    """Puts a downloaded file into the cache. A full or unusable cache never fails the download."""
    with contextlib.suppress(Exception):
        cache = driver_cache() if job.scope else None
        if cache is not None:
            try:
                cache.adopt(job.target, sha256, job.scope)
            finally:
                cache.close()


def _by_driver(job: Job, sha256: str, size: int, cancelled: Callable[[], bool], rate: float) -> Done:
    """The Driver's engine: parallel ranges, resume and a hash check before the file gets its name."""
    from av_driver.io.engine import Engine
    from av_engine.objectsource import Capabilities, ObjectSource, StorageError

    class Foreign(ObjectSource):
        def capabilities(self) -> Capabilities:
            return Capabilities(range_reads=True, batch_download=False, resume=True, compressed_objects=False, local=False)

        def read(self, digest: str, start: int = 0, end: int | None = None, cancel: object = None) -> Iterator[bytes]:
            left = (size if end is None else end) - start
            with job.open(start) as data:
                while left > 0 and (block := data.read(min(CHUNK, left))):
                    left -= len(block)
                    yield block

    folder = job.target.parent / ".engine"
    engine = Engine(Foreign(), folder, bytes_per_second=int(rate) or None)
    try:
        future = engine.submit(sha256, size)
        while not future.done():
            if cancelled():
                raise Cancelled(f"cancelled while copying {job.target.name}")
            wait([future], timeout=0.2)
        os.replace(future.result(), job.target)
    except StorageError as error:
        if error.reason == "hash_mismatch":
            raise Damaged(f"{job.target.name} does not match the sha256 the source states") from error
        raise PluginError(f"{job.target.name}: {error}") from error
    finally:
        engine.close()
    shutil.rmtree(folder, ignore_errors=True)
    return Done(job, sha256, size, True)


def fetch(job: Job, *, cancelled: Callable[[], bool] = lambda: False, throttle: Throttle | None = None,
          progress: Callable[[int], None] = lambda amount: None, reserve: int = RESERVE) -> Done:
    """Writes `job.target`, continuing a partial file left by an earlier run. The file appears only when complete and
    equal to every hash the source states."""
    job.target.parent.mkdir(parents=True, exist_ok=True)
    stated = job.hashes.get("sha256", "").lower()
    if len(stated) == 64 and job.size is not None and job.size >= BY_DRIVER and driver_on():
        need_space(job.target.parent, job.size, reserve)
        found = _from_cache(job, stated, job.size)
        done = found or _by_driver(job, stated, job.size, cancelled, throttle.rate if throttle else 0)
        if not found:
            _keep(job, stated)
        progress(done.size)
        return done
    part = job.target.with_name(job.target.name + ".part")
    digests = {name: hashlib.new(name) for name in {"sha256", *(a for a in job.hashes if a in ALGORITHMS)}}
    blob = job.hashes.get("git-blob", "").lower()
    if blob and job.size is not None:  # Git names a file by the hash of a header and the content
        digests["git-blob"] = hashlib.sha1(usedforsecurity=False) if len(blob) == 40 else hashlib.sha256()
        digests["git-blob"].update(b"blob %d\0" % job.size)
    have = 0
    if part.is_file() and job.size is not None and part.stat().st_size <= job.size:
        with open(part, "rb") as old:
            for block in iter(lambda: old.read(CHUNK), b""):
                for digest in digests.values():
                    digest.update(block)
                have += len(block)
    if job.size is not None:
        need_space(job.target.parent, job.size - have, reserve)
    # not synced: only this run uses the finished file, and a resumed part is hashed and compared like a new one
    with open(part, "ab" if have else "wb") as out:
        if job.size is None or have < job.size:
            with job.open(have) as data:
                while True:
                    if cancelled():
                        raise Cancelled(f"cancelled while copying {job.target.name}")
                    block = data.read(CHUNK)
                    if not block:
                        break
                    if job.size is not None and have + len(block) > job.size:
                        raise Damaged(f"{job.target.name} is longer than the source says")
                    if job.size is None:
                        need_space(job.target.parent, len(block), reserve)
                    out.write(block)
                    for digest in digests.values():
                        digest.update(block)
                    have += len(block)
                    progress(len(block))
                    if throttle:
                        throttle.take(len(block))
    if job.size is not None and have != job.size:
        raise Damaged(f"{job.target.name} is {have} bytes, the source says {job.size}; it continues from there next time")
    checked = False
    for name, expected in job.hashes.items():
        if name in digests:
            if digests[name].hexdigest() != expected.lower():
                part.unlink()  # resuming damaged bytes would fail for ever
                raise Damaged(f"{job.target.name} does not match the {name} the source states")
            checked = True
    os.replace(part, job.target)
    return Done(job, digests["sha256"].hexdigest(), have, checked)


def fetch_all(jobs: Iterable[Job], *, workers: int = 4, cancelled: Callable[[], bool] = lambda: False,
              throttle: Throttle | None = None, progress: Callable[[int], None] = lambda amount: None,
              reserve: int = RESERVE) -> Iterator[Done]:
    """Every job's outcome as it ends. One failed file does not stop the others; a full disk or a cancel stops all.
    At most twice `workers` jobs are taken from `jobs` before an outcome is delivered."""
    waiting = iter(jobs)

    def one(job: Job) -> Done:
        try:
            return fetch(job, cancelled=cancelled, throttle=throttle, progress=progress, reserve=reserve)
        except (DiskFull, Cancelled):
            raise
        except PluginError as error:
            return Done(job, "", 0, False, error)
        except (OSError, ConnectionError, TimeoutError) as error:
            return Done(job, "", 0, False, PluginError(f"{job.target.name}: {error}"))

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        running: set[Future[Done]] = set()
        try:
            while True:
                while len(running) < 2 * workers:
                    job = next(waiting, None)
                    if job is None:
                        break
                    running.add(pool.submit(one, job))
                if not running:
                    return
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    yield future.result()
        finally:
            for future in running:
                future.cancel()

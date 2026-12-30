"""The transfer engine: bounded workers, priority classes, one shared transfer per piece, retries, resume, rate limits.

Decisions come from the proven rules in `av_driver.rules` (admission, coalesce, retry, bandwidth); this file holds only the
threads, files and clocks around them. A piece is published into `dest_dir` only after its bytes hashed to the digest."""
from __future__ import annotations

import contextlib
import hashlib
import os
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from av_driver.core import faults, trace
from av_driver.errors import DriverError
from av_driver.io.limiter import Limiter
from av_driver.io.stats import Stats
from av_driver.rules import admission, coalesce, connections, handover, retry, window
from av_sdk.storage import CancelToken, ObjectSource, StorageError

RETRY_ATTEMPTS, RETRY_BASE_MS, RETRY_CAP_MS, RETRY_TOTAL_MS = 5, 250, 8000, 60000
BLOCK = 1 << 20
PARALLEL_BYTES, RANGE_BYTES = 64 << 20, 16 << 20  # from this size on, an object is fetched in ranges of this size
RECENT = 500


def status_of(error: BaseException) -> int:
    """The HTTP-like status the retry rule judges: 0 for a connection that failed, 429 for a rate limit, 403 for what waiting
    cannot fix."""
    if isinstance(error, StorageError):
        reason = error.reason
        return 0 if reason in ("unavailable_offline", "remote_error") else 429 if reason == "rate_limited" else 403
    return 403 if isinstance(error, OSError) and getattr(error, "errno", None) in (28, 13, 30) else 0


@dataclass
class Job:
    digest: str
    size: int
    cls: int
    seq: int
    waiters: list[Future[Path]] = field(default_factory=list)
    token: CancelToken = field(default_factory=CancelToken)
    state: tuple[int, bool] = coalesce.INIT
    running: bool = False
    asked: float = 0.0
    waited: float = 0.0
    checking: float = 0.0
    done: set[tuple[int, int]] = field(default_factory=set)  # ranges already written, kept across retries
    damaged: bool = False  # it arrived with the wrong bytes once already


class Engine:
    def __init__(self, source: ObjectSource, dest_dir: Path, *, workers: int = 8, inflight_bytes: int = 128 << 20,
                 bytes_per_second: int | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, jitter: Callable[[int], float] | None = None,
                 decoders: int = 4, total: Limiter | None = None) -> None:
        self.source, self.dest_dir = source, Path(dest_dir)
        self.workers, self.inflight_limit = max(1, workers), inflight_bytes
        self.limiter = Limiter(bytes_per_second, clock=clock, sleep=sleep, total=total)
        self.stats = Stats()
        self._decoding = threading.BoundedSemaphore(max(1, decoders))  # unpacking costs processor, unlike waiting for bytes
        self.placement: Callable[[int], None] | None = None  # pins a worker before a job (`compute.pools.Placement`)
        self.durable = True  # a download is on the disk before it is named; a cache that hashes it again before use says no
        self.recent: deque[dict[str, Any]] = deque(maxlen=RECENT)  # what was fetched lately and where its time went
        self.connections = connections.start(self.workers)  # ranges asked for at once, learned as large objects arrive
        self._requests = threading.Semaphore(self.workers)  # every request to the source holds one
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter or (lambda ceiling: random.uniform(0, ceiling))
        self._cond = threading.Condition()
        self._jobs: dict[str, Job] = {}
        self._queue: list[Job] = []
        self._busy: set[str] = set()  # digests a worker is writing: a cancelled transfer keeps its `.part` until it has stopped
        self._running = 0
        self._inflight = 0
        self._trace_id = trace.name("engine")
        self._seq = 0
        self._closed = False
        self._hashed: set[Path] = set()  # files hashed here as they arrived, not yet taken over
        self._threads: list[threading.Thread] = []

    # -- public ---------------------------------------------------------------------------------------------------

    def submit(self, digest: str, size: int, cls: int = admission.FOREGROUND) -> Future[Path]:
        """A future for the verified file of `digest`. Another request for the same digest joins the transfer in progress."""
        future: Future[Path] = Future()
        with self._cond:
            if self._closed:
                raise DriverError("switched_off", "the transfer engine is closed")
            self.stats.add("submitted")
            job = self._jobs.get(digest)
            if job is None:
                self._seq += 1
                job = Job(digest, size, cls, self._seq, asked=time.monotonic())
                self._jobs[digest] = job
            job.state, effect = coalesce.step(job.state, "join")
            job.waiters.append(future)
            future._av_job = job  # type: ignore[attr-defined]
            if effect == "start":
                self._queue.append(job)
                self._queued("wait", job)
                self._spawn()
            else:
                self.stats.add("joined")
                job.cls = min(job.cls, cls)
            self._cond.notify_all()
        return future

    def note_local(self, digest: str, size: int, seconds: float) -> None:
        """A piece taken from a local repository without a transfer counts and is explained like a fetched one."""
        for name, amount in (("finished", 1), ("bytes", size), ("seconds", seconds)):
            self.stats.add(name, amount)
        with self._cond:
            self.recent.append({"digest": digest, "bytes": size, "waited": 0.0, "checking": 0.0, "fetching": seconds, "compressed": False})

    def waiting(self) -> int:
        with self._cond:
            return len(self._jobs)

    def promote(self, digest: str, cls: int) -> None:
        """A reader now waits for a piece that was only warming: move it up."""
        with self._cond:
            job = self._jobs.get(digest)
            if job is not None:
                job.cls = min(job.cls, cls)
                self._cond.notify_all()

    def cancel(self, future: Future[Path]) -> None:
        """This reader no longer wants the piece. The transfer stops only when no reader is left."""
        with self._cond:
            job: Job | None = getattr(future, "_av_job", None)
            if job is None or future.done() or future not in job.waiters:
                return
            job.waiters.remove(future)
            job.state, effect = coalesce.step(job.state, "leave")
            future.set_exception(CancelledError())
            self.stats.add("cancelled")
            if effect == "cancel":
                job.token.cancel()
                if job in self._queue:
                    self._queue.remove(job)
                    self._queued("drop", job)
                self._jobs.pop(job.digest, None)
            self._cond.notify_all()

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            return self.stats.snapshot(queued=len(self._queue), running=self._running, inflight_bytes=self._inflight,
                                       workers=self.workers)

    def drain(self, timeout: float | None = None) -> bool:
        """Waits until nothing is queued or running."""
        end = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while self._queue or self._running:
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._cond.wait(left)
        return True

    def close(self) -> None:
        """Cancels everything that has not finished and ends the workers."""
        with self._cond:
            self._closed = True
            for job in list(self._jobs.values()):
                job.token.cancel()
                for future in job.waiters:
                    if not future.done():
                        future.set_exception(CancelledError())
                job.waiters.clear()
            for job in self._queue:
                self._queued("drop", job)
            self._queue.clear()
            self._cond.notify_all()
        for thread in self._threads:
            thread.join(timeout=5)

    def _queued(self, event: str, job: Job, **more: int) -> None:
        if trace.active():
            trace.emit(event, job.digest, by=self._trace_id, size=job.size, **more)

    # -- workers --------------------------------------------------------------------------------------------------

    def _spawn(self) -> None:
        self._threads = [t for t in self._threads if t.is_alive()]
        if len(self._threads) < self.workers:
            thread = threading.Thread(target=self._work, name="av-driver-io", daemon=True)
            self._threads.append(thread)
            thread.start()

    def _next(self) -> Job | None:
        """Blocks until a job may start (rules.admission) and returns it, or None when the engine is closed."""
        with self._cond:
            while not self._closed:
                ready = [job for job in self._queue if job.digest not in self._busy]
                index = admission.pick([job.cls for job in ready])
                if index is not None:
                    job = ready[index]
                    if admission.admit(self.workers, self.inflight_limit, self._running, self._inflight, job.size):
                        self._queue.remove(job)
                        self._busy.add(job.digest)
                        job.running = True
                        job.waited = time.monotonic() - job.asked
                        self._running += 1
                        self._inflight += job.size
                        self._queued("start", job, w=self.workers, l=self.inflight_limit)
                        return job
                self._cond.wait(1.0)
        return None

    def _work(self) -> None:
        while True:
            job = self._next()
            if job is None:
                return
            if self.placement is not None:
                self.placement(job.cls)
            self.stats.add("started")
            error: BaseException | None = None
            path: Path | None = None
            started = time.monotonic()
            try:
                with self._decoding if self._compressed(job.digest) else contextlib.nullcontext():
                    path = self._transfer(job)
            except BaseException as exc:  # reported to every waiter below
                error = exc
            with self._cond:
                self._busy.discard(job.digest)
                self._running -= 1
                self._inflight -= job.size
                self._queued("done", job)
                if self._jobs.get(job.digest) is job:
                    del self._jobs[job.digest]
                waiters, job.waiters = job.waiters, []
                if job.state[1]:
                    job.state, _ = coalesce.step(job.state, "finish")
                for future in waiters:
                    if future.done():
                        continue
                    if error is None:
                        future.set_result(path)  # type: ignore[arg-type]
                    else:
                        future.set_exception(error)
                self.stats.add("finished" if error is None else "failed")
                self.stats.add("seconds", time.monotonic() - started)
                if isinstance(error, StorageError) and error.reason == "hash_mismatch":
                    self.stats.add("integrity_failures")
                if error is None:
                    self.recent.append({"digest": job.digest, "bytes": job.size, "waited": job.waited, "checking": job.checking,
                                        "fetching": max(0.0, time.monotonic() - started - job.checking),
                                        "compressed": self._compressed(job.digest)})
                self._cond.notify_all()
            if error is not None:
                self._ranges(job).unlink(missing_ok=True)

    def _transfer(self, job: Job) -> Path:
        """Downloads, retrying with jittered backoff. A hash mismatch is tried once more from scratch, then it is a failure."""
        waits = retry.schedule(RETRY_ATTEMPTS, RETRY_BASE_MS, RETRY_CAP_MS, RETRY_TOTAL_MS)
        attempt = 0
        while True:
            try:
                return self._attempt(job)
            except StorageError as exc:
                if exc.reason == "cancelled" or job.token.cancelled:
                    raise
                if exc.reason == "hash_mismatch" and not job.damaged:
                    job.damaged = True
                    self._part(job).unlink(missing_ok=True)
                    continue
                if exc.reason == "hash_mismatch" or not retry.retryable(status_of(exc)):
                    raise
                error: BaseException = exc
            except OSError as exc:
                if not retry.retryable(status_of(exc)):
                    raise
                error = exc
            if attempt >= len(waits):
                raise error
            self.stats.add("retries")
            asked = min(int(getattr(error, "retry_after", 0) * 1000), RETRY_CAP_MS)  # a registry's own wait, within our cap
            self._sleep(max(self._jitter(waits[attempt]), asked) / 1000)
            attempt += 1
            if job.token.cancelled:
                raise StorageError("validation", "the operation was cancelled", "cancelled")

    def read_range(self, source: ObjectSource, digest: str, start: int, end: int) -> bytes:
        """Bytes `start`..`end` of an object for a caller that checks them itself (the blocks of a checksum list). They hold a
        request slot, pass the rate limit, are retried and are counted like a whole piece."""
        waits = retry.schedule(RETRY_ATTEMPTS, RETRY_BASE_MS, RETRY_CAP_MS, RETRY_TOTAL_MS)
        attempt = 0
        while True:
            try:
                data = bytearray()
                with self._requests:
                    for block in source.read(digest, start, end):
                        self.limiter.acquire(len(block))
                        data += block
                        self.stats.add("bytes", len(block))
                return bytes(data)
            except (StorageError, OSError) as exc:
                if not retry.retryable(status_of(exc)) or attempt >= len(waits):
                    raise
                asked = min(int(getattr(exc, "retry_after", 0) * 1000), RETRY_CAP_MS)
            self.stats.add("retries")
            self._sleep(max(self._jitter(waits[attempt]), asked) / 1000)
            attempt += 1

    def _compressed(self, digest: str) -> bool:
        """A local object that is not stored as its raw bytes was unpacked on the way."""
        raw = getattr(self.source, "raw_path_or_none", None)
        try:
            return raw is not None and raw(digest) is None
        except (StorageError, OSError):
            return False

    def _reject(self, job: Job, path: Path) -> None:
        """Wrong bytes are dropped the first time; the second time they are set aside, to be looked at."""
        if job.damaged and self.dest_dir.name == "partial":  # only a cache has a quarantine beside its downloads
            aside = self.dest_dir.parent / "quarantine"
            aside.mkdir(parents=True, exist_ok=True)
            path.replace(aside / f"{job.digest}.download")
        else:
            path.unlink(missing_ok=True)

    def take_hash(self, path: Path) -> bool:
        """Whether this engine verified the bytes of `path` as it wrote them, asked once by whoever stores the file."""
        with self._cond:
            return handover.take(self._hashed, path)

    def _verified(self, job: Job, dest: Path, got: str) -> Path:
        with self._cond:
            handover.arrived(self._hashed, dest, job.digest, got)
        trace.emit("verify", job.digest)
        return dest

    def _part(self, job: Job) -> Path:
        return self.dest_dir / (job.digest + ".part")

    def _attempt(self, job: Job) -> Path:
        dest = self.dest_dir / job.digest
        if dest.is_file():
            return dest
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        part = self._part(job)
        can = self.source.capabilities()
        if job.size >= PARALLEL_BYTES and self.workers > 1 and can.range_reads and not can.local and not part.is_file():
            return self._in_ranges(job, dest)
        h = hashlib.sha256()
        have = 0
        if part.is_file() and can.range_reads:
            with open(part, "rb") as old:
                while block := old.read(BLOCK):
                    h.update(block)
                    have += len(block)
            self.stats.add("resumed_bytes", have)
        else:
            part.unlink(missing_ok=True)
        trace.emit("download", job.digest)
        with self._requests, open(part, "ab" if have else "wb") as out:
            for block in self.source.read(job.digest, have, None, job.token):
                if not self.limiter.acquire(len(block), lambda: job.token.cancelled):
                    job.token.check()
                before = time.perf_counter()
                h.update(block)
                job.checking += time.perf_counter() - before
                out.write(block)
                faults.point("io.mid-download")
                self.stats.add("bytes", len(block))
            out.flush()
            if self.durable:
                os.fsync(out.fileno())
        faults.point("io.before-verify")
        if h.hexdigest() != job.digest:
            self._reject(job, part)
            raise StorageError("integrity_failed", f"object {job.digest[:12]} does not match its hash", "hash_mismatch")
        faults.point("io.after-verify")
        part.replace(dest)
        return self._verified(job, dest, h.hexdigest())

    # -- large objects in parallel ranges -------------------------------------------------------------------------

    def _ranges(self, job: Job) -> Path:
        return self.dest_dir / (job.digest + ".ranges")

    def _range(self, job: Job, whole: Path, low: int, high: int) -> None:
        with self._requests, open(whole, "r+b") as out:
            out.seek(low)
            got = 0
            for block in self.source.read(job.digest, low, high, job.token):
                if not self.limiter.acquire(len(block), lambda: job.token.cancelled):
                    job.token.check()
                out.write(block)
                faults.point("io.mid-download")
                got += len(block)
                self.stats.add("bytes", len(block))
        if got != high - low:
            raise StorageError("validation", f"object {job.digest[:12]}: a range arrived incomplete", "remote_error")

    def _hash_up_to(self, path: Path, hasher: Any, done: set[tuple[int, int]], at: list[int], job: Job) -> None:
        """Hashes what has arrived from the start on, while later ranges are still under way (`rules.window`)."""
        end = window.reach(tuple(done), at[0])
        if end <= at[0]:
            return
        started = time.perf_counter()
        with open(path, "rb") as arrived:
            arrived.seek(at[0])
            while at[0] < end:
                block = arrived.read(min(BLOCK, end - at[0]))
                if not block:
                    break  # pragma: no cover - the file is as long as the object from the start
                hasher.update(block)
                at[0] += len(block)
        job.checking += time.perf_counter() - started

    def _in_ranges(self, job: Job, dest: Path) -> Path:
        """Ranges in rounds; how many per round follows `rules.connections`. The whole file is hashed, in order and while it
        arrives, before it is published."""
        whole = self._ranges(job)
        trace.emit("download", job.digest)
        if not whole.is_file() or not job.done:
            job.done = set()
            # empty, not stretched to its size first: Windows writes every byte of a stretch, and ranges arrive about in order
            whole.write_bytes(b"")
        todo = [r for r in connections.ranges(job.size, RANGE_BYTES) if r not in job.done]
        hashing: list[Future[None]] = []
        before = 0
        h, at = hashlib.sha256(), [0]
        with ThreadPoolExecutor(1, thread_name_prefix="av-driver-hash") as hasher, \
                ThreadPoolExecutor(self.workers, thread_name_prefix="av-driver-range") as pool:
            while todo:
                round_, todo = todo[:self.connections], todo[self.connections:]
                began = self._clock()
                asked = [(r, pool.submit(self._range, job, whole, *r)) for r in round_]
                error: BaseException | None = None
                arrived = 0
                for r, future in asked:
                    try:
                        future.result()
                        job.done.add(r)
                        arrived += r[1] - r[0]
                        hashing.append(hasher.submit(self._hash_up_to, whole, h, set(job.done), at, job))
                    except (StorageError, OSError) as exc:
                        error = exc
                rate = int(arrived / max(self._clock() - began, 1e-6))
                self.connections = connections.after(self.connections, self.workers, before, rate, error is not None)
                before = rate
                if error is not None:
                    raise error
        for each in hashing:
            each.result()  # a disk that cannot be read says so here
        self._hash_up_to(whole, h, job.done, at, job)  # what an earlier attempt had fetched
        if self.durable:
            with open(whole, "r+b") as written:
                os.fsync(written.fileno())
        faults.point("io.before-verify")
        if h.hexdigest() != job.digest:
            job.done = set()
            self._reject(job, whole)
            raise StorageError("integrity_failed", f"object {job.digest[:12]} does not match its hash", "hash_mismatch")
        faults.point("io.after-verify")
        whole.replace(dest)
        return self._verified(job, dest, h.hexdigest())

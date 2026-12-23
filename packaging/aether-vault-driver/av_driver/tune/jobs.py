"""The jobs tuning chooses for. Each candidate proves itself first (same result as the simplest one) and is then measured."""
from __future__ import annotations

import hashlib
import os
import statistics
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from av_sdk import storage

RUNS = 5


@dataclass(frozen=True)
class Candidate:
    name: str
    run: Callable[[], bytes]  # does the work once and returns its result, to compare
    size: int  # bytes of work, for MB/s
    usable: bool = True


@dataclass(frozen=True)
class Job:
    name: str
    title: str
    candidates: tuple[Candidate, ...]  # simplest first


def measure(candidate: Candidate, expected: bytes | None, runs: int = RUNS,
            clock: Callable[[], float] = time.perf_counter) -> tuple[bool, int, int]:
    """(passed the self-test, median MB/s, spread MB/s). A candidate that raises or differs has not passed."""
    rates = []
    try:
        for _ in range(runs):
            started = clock()
            result = candidate.run()
            taken = max(clock() - started, 1e-9)
            if expected is not None and result != expected:
                return False, 0, 0
            rates.append(candidate.size / taken / 1e6)
    except Exception:  # an implementation that fails here is one that is not used
        return False, 0, 0
    median = statistics.median(rates)
    spread = statistics.median(abs(rate - median) for rate in rates)
    return True, int(median), int(spread)


def hashing(size: int = 8 << 20, chunks: int = 8, cpus: int | None = None) -> Job:
    """How many threads verify pieces side by side."""
    data = [os.urandom(size // chunks) for _ in range(chunks)]
    cpus = cpus or os.cpu_count() or 1

    def with_workers(workers: int) -> Callable[[], bytes]:
        def run() -> bytes:
            with ThreadPoolExecutor(workers) as pool:
                return b"".join(pool.map(lambda block: hashlib.sha256(block).digest(), data))
        return run

    counts = sorted({1, 2, max(1, cpus // 4), max(1, cpus // 2), cpus})
    return Job("hash_workers", "Checksums: processor threads", tuple(Candidate(str(n), with_workers(n), size) for n in counts))


def ungrouping(size: int = 8 << 20) -> Job:
    """Which kernel undoes the byte grouping of compressed model files."""
    block = os.urandom(size)

    def with_backend(name: str) -> Callable[[], bytes]:
        return lambda: storage.ungroup(block, 4, name)

    return Job("ungroup", "Decompression: byte reordering", tuple(Candidate(n, with_backend(n), size)
                                                                  for n in storage.ungroup_backends()))


def reading(folder: Path, size: int = 32 << 20) -> Job:
    """The block size cache files are read with."""
    handle, name = tempfile.mkstemp(dir=folder, prefix="tune-")
    with os.fdopen(handle, "wb") as out:
        out.write(os.urandom(size))
    path = Path(name)

    def with_block(block: int) -> Callable[[], bytes]:
        def run() -> bytes:
            digest = hashlib.sha256()
            with open(path, "rb", buffering=0) as source:
                while chunk := source.read(block):
                    digest.update(chunk)
            return digest.digest()
        return run

    return Job("read_block", "Disk: read size",
               tuple(Candidate(str(block), with_block(block), size) for block in (64 << 10, 1 << 20, 8 << 20)))

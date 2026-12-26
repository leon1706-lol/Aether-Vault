"""The jobs tuning chooses for. Each candidate proves itself first (same result as the simplest one) and is then measured."""
from __future__ import annotations

import hashlib
import os
import random
import statistics
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from av_driver.accel import pipeline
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


#: Published SHA-256 results (FIPS 180-2 examples and the empty message).
VECTORS = (
    (b"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    (b"abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
    (b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"),
)


def checksum_self_test(session: Any, rounds: int = 1000, longest: int = 300) -> None:
    """The card's checksum kernel gives the published results and, for `rounds` random lengths, the processor's. Raises."""
    source, out = session.alloc(longest), session.alloc(32)
    try:
        draw = random.Random(1)
        inputs = [data for data, _ in VECTORS] + [draw.randbytes(draw.randrange(1, longest)) for _ in range(rounds)]
        expected = [bytes.fromhex(hexed) for _, hexed in VECTORS] + [hashlib.sha256(d).digest() for d in inputs[len(VECTORS):]]
        for data, right in zip(inputs, expected):
            session.write(source, data or bytes(1))
            session.launch("av_sha256_blocks", [("p", source), ("u64", len(data)), ("u64", max(len(data), 1)), ("u64", 1), ("p", out)], 1)
            if bytes(session.copy_out(out, 32)) != right:
                raise ValueError(f"the card's checksum of {len(data)} bytes is wrong")
    finally:
        session.free(source)
        session.free(out)


def checksums(session: Any, size: int = 64 << 20) -> Job:
    """Who checks the 1 MiB blocks of a large piece: the processor's cores or the graphics card."""
    data = os.urandom(size)
    block, count = 1 << 20, size >> 20

    def processor() -> bytes:
        with ThreadPoolExecutor(os.cpu_count() or 1) as pool:
            return b"".join(pool.map(lambda i: hashlib.sha256(data[i * block:(i + 1) * block]).digest(), range(count)))

    source, out = session.alloc(size), session.alloc(32 * count)

    tested: list[bool] = []

    def card() -> bytes:
        if not tested:
            checksum_self_test(session)  # a card that fails here is one that is not chosen
            tested.append(True)
        session.write(source, data)
        session.launch("av_sha256_blocks", [("p", source), ("u64", size), ("u64", block), ("u64", count), ("p", out)], count)
        return bytes(session.copy_out(out, 32 * count))

    return Job("block_checksums", "Checksums of blocks, processor against graphics card (comparison only: the Driver checks on the processor)",
               (Candidate("processor", processor, size), Candidate("graphics card", card, size)))


def transfer(session: Any, size: int = 128 << 20) -> Job:
    """The size of the staging buffers a model is copied through."""
    data = memoryview(os.urandom(size))
    target = session.alloc(size)

    def with_chunk(chunk: int) -> Callable[[], bytes]:
        def run() -> bytes:
            def fill(view: memoryview, offset: int) -> None:
                view[:] = data[offset:offset + len(view)]

            pipeline.run(session, [pipeline.Source(size, fill)], [target], chunk=chunk)
            return b""
        return run

    return Job("gpu_chunk", "Graphics card: staging buffer size",
               tuple(Candidate(str(chunk), with_chunk(chunk), size) for chunk in (4 << 20, 16 << 20, 64 << 20)))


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

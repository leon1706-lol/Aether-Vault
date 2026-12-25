"""Data with a fixed seed and the reads that are timed. A run uses a scratch repository and a Driver folder of its own, so
the user's cache and mounts are never touched."""
from __future__ import annotations

import contextlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from av_sdk import storage

SEED = 20261224
BLOCK = 1 << 20


@dataclass(frozen=True)
class Size:
    small_files: int
    large_mb: int
    tensors: int
    tensor_mb: int
    random_reads: int
    shards: int = 0
    shard_mb: int = 0
    gguf_mb: int = 0
    members: int = 0
    member_kb: int = 0


QUICK = Size(small_files=200, large_mb=32, tensors=8, tensor_mb=2, random_reads=50, shards=4, shard_mb=4, gguf_mb=16,
             members=200, member_kb=96)
FULL = Size(small_files=5000, large_mb=1024, tensors=300, tensor_mb=8, random_reads=500, shards=20, shard_mb=64, gguf_mb=512,
            members=5000, member_kb=4)
PLAN = Size(small_files=100_000, large_mb=8192, tensors=300, tensor_mb=20, random_reads=500, shards=20, shard_mb=256, gguf_mb=4096,
            members=50_000, member_kb=4)  # the plan's sizes: about 30 GiB of disk and hours of time


def write_data(root: Path, size: Size) -> None:
    """Small files, one large file and a safetensors file, the same bytes on every run."""
    rng = random.Random(SEED)
    small = root / "small"
    small.mkdir(parents=True)
    for number in range(size.small_files):
        (small / f"{number:06}.bin").write_bytes(rng.randbytes(4096))
    with open(root / "large.bin", "wb") as handle:
        for _ in range(size.large_mb):
            handle.write(rng.randbytes(BLOCK))
    write_safetensors(root / "model.safetensors", size.tensors, size.tensor_mb * BLOCK, rng)


def write_safetensors(path: Path, count: int, each: int, rng: random.Random) -> None:
    header = {f"layer.{i:04}": {"dtype": "U8", "shape": [each], "data_offsets": [i * each, (i + 1) * each]} for i in range(count)}
    text = json.dumps(header, separators=(",", ":")).encode()
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(text)) + text)
        for _ in range(count):
            handle.write(rng.randbytes(each))


def av(folder: Path, *args: str, **env: str) -> None:
    command = [sys.executable, "-c", "from av_cli.main import cli; cli()", *args]
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "AV_NO_DAEMON": "1", **env}, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"av {' '.join(args)} failed: {done.stderr or done.stdout}")


def make_repository(root: Path, size: Size) -> None:
    root.mkdir(parents=True)
    av(root, "init", "--mode", "local", "--yes", "--no-repl")
    write_data(root, size)
    av(root, "add", ".")
    av(root, "commit", "-m", "benchmark data", "--no-upload")  # nothing is ever sent anywhere


def files_of(folder: Path) -> list[str]:
    names = [p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()]
    return sorted(n for n in names if n == "large.bin" or n == "model.safetensors" or n.startswith("small/"))


def read_file(path: Path) -> int:
    total = 0
    with open(path, "rb", buffering=0) as handle:
        while block := handle.read(BLOCK):
            total += len(block)
    return total


def first_byte(path: Path) -> None:
    with open(path, "rb", buffering=0) as handle:
        handle.read(1)


def read_all(folder: Path, names: list[str], readers: int = 1) -> int:
    with ThreadPoolExecutor(readers) as pool:
        return sum(pool.map(lambda name: read_file(folder / name), names))


def random_reads(path: Path, count: int, length: int = 4096) -> list[float]:
    """Milliseconds of each read."""
    rng, size, taken = random.Random(SEED), path.stat().st_size, []
    with open(path, "rb", buffering=0) as handle:
        for _ in range(count):
            offset = rng.randrange(0, max(1, size - length))
            started = time.perf_counter()
            handle.seek(offset)
            handle.read(length)
            taken.append((time.perf_counter() - started) * 1000)
    return taken


def sdk_read(repository: storage.Repository, paths: list[str], readers: int = 1) -> int:
    snapshot = repository.resolve("main")
    digests = [piece.digest for name in paths for piece in snapshot.files[name].pieces]
    with ThreadPoolExecutor(readers) as pool:
        return sum(pool.map(lambda digest: sum(len(block) for block in repository.objects.read(digest)), digests))


def materialise(repository: storage.Repository, paths: list[str], target: Path) -> None:
    """A full download: every file written out, checked, before anything is read."""
    snapshot = repository.resolve("main")
    for name in paths:
        out = target / name
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "wb") as handle:
            for piece in snapshot.files[name].pieces:
                for block in repository.objects.read(piece.digest):
                    handle.write(block)
        if not storage.verify_file(out, snapshot.files[name].hash):
            raise RuntimeError(f"{name} does not match its hash after writing")


def download_then_read(repository: storage.Repository, paths: list[str], target: Path) -> None:
    materialise(repository, paths, target)
    read_all(target, paths)


@contextlib.contextmanager
def scratch() -> Iterator[Path]:
    """A temporary folder that also holds the Driver's state for the run."""
    before = os.environ.get("AV_DRIVER_HOME")
    base = Path(tempfile.mkdtemp(prefix="av-bench-"))
    os.environ["AV_DRIVER_HOME"] = str(base / "driver")
    try:
        yield base
    finally:
        if before is None:
            del os.environ["AV_DRIVER_HOME"]
        else:
            os.environ["AV_DRIVER_HOME"] = before
        remove(base)


def remove(folder: Path, tries: int = 50) -> None:
    """A runtime that is just ending may still hold its index for a moment."""
    for _ in range(tries - 1):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.2)
    shutil.rmtree(folder, ignore_errors=True)


def timed(work: Callable[[], object]) -> float:
    started = time.perf_counter()
    work()
    return time.perf_counter() - started

"""What a mount saves when only part of the data is wanted: the three training patterns with and without the hint, one tensor,
one member of a large archive, and the files that changed between two versions. Every read starts with an empty cache."""
from __future__ import annotations

import io
import json
import random
import struct
import tarfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.bench import workloads as w

PATTERNS = ("sequential", "shard", "random")
CHANGED_SHARE = 20  # every 20th shard differs in the second version: 5%


def write_gguf(path: Path, count: int, each: int, rng: random.Random) -> None:
    """A version 3 GGUF file of `count` 8-bit tensors of `each` bytes (a multiple of 32, the default alignment)."""
    def text(value: str) -> bytes:
        return struct.pack("<Q", len(value)) + value.encode()

    head = bytearray(b"GGUF" + struct.pack("<IQQ", 3, count, 0))
    for number in range(count):
        head += text(f"blk.{number}.weight") + struct.pack("<IQIQ", 1, each, 24, number * each)
    head += bytes(-len(head) % 32)
    with open(path, "wb") as handle:
        handle.write(head)
        for _ in range(count):
            handle.write(rng.randbytes(each))


def make_repository(root: Path, size: w.Size) -> None:
    """Shards, one large file, a safetensors and a GGUF file and a tar, committed twice: the second time with 5% of the
    shards changed. Checksum lists are on, so ranges and archive members can be fetched by themselves."""
    rng = random.Random(w.SEED)
    root.mkdir(parents=True)
    w.av(root, "init", "--mode", "local", "--yes", "--no-repl")
    (root / "shards").mkdir()
    for number in range(size.shards):
        with open(root / "shards" / f"shard-{number:03}.bin", "wb") as handle:
            for _ in range(size.shard_mb):
                handle.write(rng.randbytes(w.BLOCK))
    with open(root / "large.bin", "wb") as handle:
        for _ in range(size.large_mb):
            handle.write(rng.randbytes(w.BLOCK))
    w.write_safetensors(root / "model.safetensors", size.tensors, size.tensor_mb * w.BLOCK, rng)
    write_gguf(root / "model.gguf", size.tensors, max(32, size.gguf_mb * w.BLOCK // size.tensors // 32 * 32), rng)
    with tarfile.open(root / "data.tar", "w") as archive:
        for number in range(size.members):
            member = tarfile.TarInfo(f"m{number:06}.bin")
            member.size = size.member_kb * 1024
            archive.addfile(member, io.BytesIO(rng.randbytes(member.size)))
    w.av(root, "add", ".", AV_BLOCKLISTS="on")
    w.av(root, "commit", "-m", "first version", "--no-upload", AV_BLOCKLISTS="on")
    for number in range(0, size.shards, CHANGED_SHARE):
        with open(root / "shards" / f"shard-{number:03}.bin", "r+b") as handle:
            handle.write(rng.randbytes(w.BLOCK))
    w.av(root, "add", ".", AV_BLOCKLISTS="on")
    w.av(root, "commit", "-m", "5 percent of the shards changed", "--no-upload", AV_BLOCKLISTS="on")


def read_pattern(folder: Path, pattern: str, size: w.Size) -> None:
    if pattern == "sequential":
        w.read_file(folder / "large.bin")
    elif pattern == "shard":
        for number in range(size.shards):
            w.read_file(folder / "shards" / f"shard-{number:03}.bin")
    else:
        w.random_reads(folder / "large.bin", size.random_reads)


def one_tensor(folder: Path) -> None:
    with open(folder / "model.safetensors", "rb") as handle:
        header = json.loads(handle.read(struct.unpack("<Q", handle.read(8))[0]))
        start, end = header["layer.0001"]["data_offsets"]
        handle.seek(start, io.SEEK_CUR)
        handle.read(end - start)


def measure(mounting: Any, size: w.Size, runs: int, summary: Callable[[list[float]], dict[str, float]]) -> dict[str, Any]:
    """`mounting` is `run.Mounting` over the repository `make_repository` wrote."""
    seconds: dict[str, list[float]] = {}
    fetched: dict[str, list[float]] = {}

    def cold(name: str, work: Callable[[Path], object], **options: Any) -> None:
        mounting.empty()
        mounting.mount(**options)
        folder = Path(mounting.path)
        seconds.setdefault(name, []).append(w.timed(lambda: work(folder)))
        mounting.empty()  # its sample holds what this runtime alone fetched
        fetched.setdefault(name, []).append(mounting.used[-1]["fetched_bytes_total"] / 1e6)

    def after_a_change() -> None:
        """The first version is in the cache; then the second one is read."""
        mounting.empty()
        mounting.mount(ref="main~1")
        read_pattern(Path(mounting.path), "shard", size)
        mounting.sample()
        before = mounting.used[-1]["fetched_bytes_total"]
        mounting.unmount()
        mounting.mount()
        folder = Path(mounting.path)
        name = "shards after 5% changed, the first version cached"
        seconds.setdefault(name, []).append(w.timed(lambda: read_pattern(folder, "shard", size)))
        mounting.sample()
        fetched.setdefault(name, []).append((mounting.used[-1]["fetched_bytes_total"] - before) / 1e6)
        mounting.unmount()

    for pattern in PATTERNS:
        mounting.driver.workloads.register(f"bench-{pattern}", pattern=pattern)
    for _ in range(runs):
        for pattern in PATTERNS:
            cold(f"{pattern} reading", lambda folder, p=pattern: read_pattern(folder, p, size))
            cold(f"{pattern} reading, with the hint", lambda folder, p=pattern: read_pattern(folder, p, size),
                 workload=f"bench-{pattern}")
        cold("one tensor of the safetensors file", one_tensor)
        cold("one member of the archive", lambda folder: w.read_file(folder / "data.tar.contents" / "m000001.bin"),
             archives=True)
        after_a_change()
    return {name: {"seconds": summary(values), "fetched_mb": summary(fetched[name])} for name, values in seconds.items()}

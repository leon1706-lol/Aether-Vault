#!/usr/bin/env python3
"""The benchmark cases that need a remote and a narrow line: a few tensors against the whole file, a training hint against
none, and one archive member against the whole archive.

    python scripts/driver_bench_scenarios.py [--mbps 20] [--delay-ms 0] [--runs 3] [--json FILE]
A stand-in registry on this computer serves a scratch repository; the Driver folder is a scratch one too."""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from av_driver import api  # noqa: E402
from av_driver.bench import workloads as w  # noqa: E402
from tests.driver.io.faultserver import FaultServer  # noqa: E402

MB = 1 << 20
TENSORS, TENSOR_BYTES = 16, 4 * MB
SHARDS, SHARD_BYTES = 8, 4 * MB
MEMBERS, MEMBER_BYTES = 512, 64 * 1024
THINK = 0.3  # seconds a training step works on one shard
ITEMS, ITEM_BYTES, ITEM_THINK = 64, 512 * 1024, 0.05


def make_source(root: Path) -> None:
    rng = random.Random(w.SEED)
    root.mkdir(parents=True)
    w.av(root, "init", "--mode", "local", "--yes", "--no-repl")
    w.write_safetensors(root / "model.safetensors", TENSORS, TENSOR_BYTES, rng)
    (root / "shards").mkdir()
    for number in range(SHARDS):
        (root / "shards" / f"{number:02}.bin").write_bytes(rng.randbytes(SHARD_BYTES))
    (root / "items").mkdir()
    for number in range(ITEMS):
        (root / "items" / f"{number:03}.bin").write_bytes(rng.randbytes(ITEM_BYTES))
    with tarfile.open(root / "members.tar", "w") as archive:
        for number in range(MEMBERS):
            info = tarfile.TarInfo(f"m/{number:04}.bin")
            info.size = MEMBER_BYTES
            archive.addfile(info, io.BytesIO(rng.randbytes(MEMBER_BYTES)))
    w.av(root, "config", "--blocklists", "on")  # the archive index is stored with them
    w.av(root, "add", ".")
    w.av(root, "commit", "-m", "scenario data", "--no-upload")


def command(*args: str, cwd: Path) -> str:
    done = subprocess.run([sys.executable, "-c", "from av_cli.main import cli; cli()", *args], cwd=cwd, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"av {' '.join(args)} failed: {done.stderr or done.stdout}")
    return done.stdout


def fetched() -> float:
    for line in str(api.metrics()["text"] or "").splitlines():
        if line.startswith("av_driver_fetched_bytes_total "):
            return float(line.split()[1])
    return 0.0


SERVED = [0]  # bytes of the objects the registry was asked for; the runtime's counter misses what a program reads itself


def counted(fault):
    def answer(handler, digest: str, data: bytes) -> bool:
        SERVED[0] += len(data)
        return fault(handler, digest, data)

    return answer


class Case:
    """A mount of the remote version with an empty cache."""

    def __init__(self, client: Path, *options: str) -> None:
        self.client, self.options = client, options

    def __enter__(self) -> Path:
        api.stop()
        api.cache_clear()
        self.point = Path(tempfile.mkdtemp(dir=self.client.parent))
        command("fs", "mount", str(self.point), "--repo", "remote://demo", "--ref", "main", "--name", "scenario",
                *self.options, cwd=self.client)
        return self.point

    def __exit__(self, *_: object) -> None:
        command("fs", "unmount", str(self.point), cwd=self.client)


def some_tensors(folder: Path) -> None:
    """The header and two tensors, the way a loader that wants two layers reads."""
    with open(folder / "model.safetensors", "rb") as handle:
        length = int.from_bytes(handle.read(8), "little")
        header = json.loads(handle.read(length))
        for name in ("layer.0003", "layer.0011"):
            start, end = header[name]["data_offsets"]
            handle.seek(8 + length + start)
            assert len(handle.read(end - start)) == TENSOR_BYTES


def epoch(folder: Path) -> None:
    for number in range(SHARDS):
        w.read_all(folder, [f"shards/{number:02}.bin"])
        time.sleep(THINK)


def shuffled_epoch(client: Path, hinted: bool) -> tuple[float, float]:
    """One shuffled epoch of single items, as a map-style loader reads them: with or without the prefetch sampler, which is
    what the random pattern does."""
    from torch import Generator, randperm

    from av_driver.integrations.torch import AvDataset, PrefetchSampler

    api.stop()
    api.cache_clear()
    before = SERVED[0]
    outside = os.getcwd()
    os.chdir(client)  # the remote of an address is looked up in the repository around the working folder
    try:
        dataset = AvDataset("av://demo@main/items", repo="remote://demo")
    finally:
        os.chdir(outside)
    if hinted:
        order = PrefetchSampler(dataset, seed=1, ahead=8)
    else:
        generator = Generator()
        generator.manual_seed(1)
        order = randperm(len(dataset), generator=generator).tolist()

    def read() -> None:
        for index in order:
            assert len(dataset[index][1]) == ITEM_BYTES
            time.sleep(ITEM_THINK)

    seconds = w.timed(read)
    time.sleep(1.0)
    return seconds, (SERVED[0] - before) / 1e6


def one_member(folder: Path) -> None:
    assert (folder / "members.tar.contents" / "m" / "0300.bin").stat().st_size == MEMBER_BYTES
    (folder / "members.tar.contents" / "m" / "0300.bin").read_bytes()


def measure(client: Path, runs: int) -> dict[str, dict[str, float]]:
    found: dict[str, list[tuple[float, float]]] = {}

    def once(name: str, options: tuple[str, ...], read, hint: str | None = None) -> None:
        with Case(client, *options) as folder:
            if hint:
                command("driver", "workload", "train", "bench", "--pattern", hint, "--mount", "scenario", "--shards", "shards/*",
                        cwd=client)
            before = fetched()
            seconds = w.timed(lambda: read(folder))
            time.sleep(1.0)  # read-ahead still running counts as transfer
            found.setdefault(name, []).append((seconds, (fetched() - before) / 1e6))

    for _ in range(runs):
        once("two tensors of sixteen, mounted", (), some_tensors)
        once("the whole safetensors file, mounted", (), lambda folder: w.read_all(folder, ["model.safetensors"]))
        once("one epoch of shards, no hint", (), epoch)
        once("one epoch of shards, shard hint", (), epoch, "shard")
        once("sequential read of the whole file, sequential hint", (),
             lambda folder: w.read_all(folder, ["model.safetensors"]), "sequential")
        for name, hinted in (("one shuffled epoch of items, no hint", False), ("the same, random pattern", True)):
            found.setdefault(name, []).append(shuffled_epoch(client, hinted))
        once("one member of an archive", ("--archives",), one_member)
        once("the whole archive", (), lambda folder: w.read_all(folder, ["members.tar"]))
    return {name: {"seconds": round(statistics.median(s for s, _ in values), 3),
                   "fetched_mb": round(statistics.median(b for _, b in values), 1)} for name, values in found.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mbps", type=float, default=20, help="what the registry sends per second and connection, in MB")
    parser.add_argument("--delay-ms", type=float, default=0, help="how long the registry waits before it answers for an object")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        base = Path(temporary)
        os.environ.update(AV_DRIVER_HOME=str(base / "driver"), AV_HOME=str(base / "home"), AV_NO_DAEMON="1")
        make_source(base / "source")
        server = FaultServer(base / "source")
        server.bytes_per_second = int(args.mbps * 1e6)
        server.delay_seconds = args.delay_ms / 1000
        server.fault = counted(server.fault)
        client = base / "client"
        client.mkdir()
        w.av(client, "init", "--mode", "local", "--yes", "--no-repl")
        config = json.loads((client / ".av" / "config").read_text(encoding="utf-8"))
        config.update(remote_url=server.url, remote_api_token="scenario")
        (client / ".av" / "config").write_text(json.dumps(config), encoding="utf-8")
        try:
            api.enable(["core", "io", "security", "cache", "data", "fs"])
            result = measure(client, args.runs)
        finally:
            api.stop()
            server.stop()
    print(f"| Case ({args.mbps:g} MB/s per connection, {args.delay_ms:g} ms delay, {args.runs} runs, median) | Seconds | Fetched, MB |\n|---|---|---|")
    for name, row in result.items():
        print(f"| {name} | {row['seconds']:g} | {row['fetched_mb']:g} |")
    if args.json:
        args.json.write_text(json.dumps({"version": 1, "mbps": args.mbps, "runs": args.runs, "cases": result}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

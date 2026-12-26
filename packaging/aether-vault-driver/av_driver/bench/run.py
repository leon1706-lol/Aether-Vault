"""Times the five ways of reading, several runs in mixed order, and keeps every raw value."""
from __future__ import annotations

import contextlib
import platform
import random
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from av_sdk import storage

from av_driver import api, driver_version
from av_driver.bench import paths
from av_driver.bench import workloads as w
from av_driver.core import config
from av_driver.errors import DriverError
from av_driver.public import Driver, Mount

COUNTED = ("served_bytes_total", "fetched_bytes_total", "cache_hits_total", "cache_misses_total")
WAYS = ("local", "sdk", "download", "mount_cold", "mount_warm")
WORKLOADS = {"small": "many small files", "large": "one large file", "model": "safetensors file"}


def median_spread(values: list[float]) -> dict[str, float]:
    middle = statistics.median(values)
    return {"median": round(middle, 3), "spread": round(statistics.median(abs(v - middle) for v in values), 3)}


def names_of(kind: str, names: list[str]) -> list[str]:
    wanted = {"small": lambda n: n.startswith("small/"), "large": lambda n: n == "large.bin",
              "model": lambda n: n == "model.safetensors"}[kind]
    return [n for n in names if wanted(n)]


class Mounting:
    """One mount of the scratch repository; `cold` empties the cache first and ends the runtime, so memory is empty too."""

    def __init__(self, repo: Path) -> None:
        self.repo, self.driver, self.path = repo, Driver.open(), ""
        self.used: list[dict[str, float]] = []  # one entry per runtime, read before it ends

    def mount(self, **options: Any) -> float:
        started = time.perf_counter()
        self.path = self.driver.fs.mount(Mount(**{"repo": str(self.repo), "ref": "main", **options}))
        return (time.perf_counter() - started) * 1000

    def unmount(self) -> None:
        if self.path:
            self.driver.fs.unmount(self.path)
            self.path = ""

    def sample(self) -> None:
        """What the running runtime has used so far."""
        if not self.path:
            return
        try:
            info = api.runtime_info()
        except DriverError:  # it ended meanwhile: there is nothing left to read
            return
        counted = {line.split()[0]: float(line.split()[1]) for line in (api.metrics()["text"] or "").splitlines()
                   if line.startswith("av_driver_")}
        self.used.append({"cpu_s": info["cpu_seconds"], "memory_mb": info["peak_memory_mb"],
                          **{name: counted.get(f"av_driver_{name}", 0.0) for name in COUNTED}})

    def empty(self) -> None:
        self.sample()
        self.unmount()
        api.stop()
        api.cache_clear()


def measure(base: Path, size: w.Size, runs: int, mounts: bool, say: Callable[[str], None] = lambda _text: None) -> dict[str, Any]:
    repo = base / "repo"
    say("writing the test data and committing it")
    w.make_repository(repo, size)
    repository = storage.open_repository(repo)
    names = w.files_of(repo)
    downloaded = base / "downloaded"
    raw: dict[str, dict[str, list[float]]] = {kind: {way: [] for way in WAYS} for kind in WORKLOADS}
    first: dict[str, list[float]] = {way: [] for way in WAYS}
    latency: dict[str, list[float]] = {"local": [], "mount_warm": []}
    mount_ms: list[float] = []
    readers: dict[str, list[float]] = {}
    mounting = Mounting(repo) if mounts else None
    ways = [way for way in WAYS if mounts or not way.startswith("mount")]
    order = random.Random(w.SEED)
    try:
        if mounts:
            api.enable(["core", "io", "security", "cache", "data", "fs"])
        for run in range(runs):
            say(f"run {run + 1} of {runs}")
            for kind in WORKLOADS:
                chosen = names_of(kind, names)
                shuffled = ways[:]
                order.shuffle(shuffled)
                for way in shuffled:
                    if way == "local":
                        raw[kind][way].append(w.timed(partial(w.read_all, repo, chosen)))
                        first[way].append(w.timed(partial(w.first_byte, repo / chosen[0])) * 1000)
                    elif way == "sdk":
                        raw[kind][way].append(w.timed(partial(w.sdk_read, repository, chosen)))
                    elif way == "download":
                        target = downloaded / f"{run}-{kind}"
                        raw[kind][way].append(w.timed(partial(w.download_then_read, repository, chosen, target)))
                    else:
                        assert mounting is not None
                        if way == "mount_cold":
                            mounting.empty()
                        if not mounting.path:
                            mount_ms.append(mounting.mount())
                        folder = Path(mounting.path)
                        if way == "mount_cold":
                            first[way].append(w.timed(partial(w.first_byte, folder / chosen[0])) * 1000)
                            mounting.empty()
                            mounting.mount()
                            folder = Path(mounting.path)
                        else:
                            w.read_all(folder, chosen)  # whatever ran before, the data is there when the timing starts
                        raw[kind][way].append(w.timed(partial(w.read_all, folder, chosen)))
            latency["local"].append(statistics.median(w.random_reads(repo / "large.bin", size.random_reads)))
            if mounting is not None:
                if not mounting.path:  # pragma: no cover - every run so far leaves it mounted
                    mounting.mount()
                w.read_all(Path(mounting.path), ["large.bin"])  # a later cold run has emptied the cache since it was read
                latency["mount_warm"].append(statistics.median(w.random_reads(Path(mounting.path) / "large.bin", size.random_reads)))
            small = names_of("small", names)
            if mounting is not None:
                w.read_all(Path(mounting.path), small)  # or only the first count of readers would read them cold
            for count in (1, 4, 16):
                folder = Path(mounting.path) if mounting is not None else repo
                readers.setdefault(str(count), []).append(len(small) / w.timed(partial(w.read_all, folder, small, count)))
    finally:
        if mounting is not None:
            with contextlib.suppress(DriverError):  # a mount that is already gone must not hide why
                mounting.sample()
                mounting.unmount()
            api.stop()
    partial_reads = None
    if mounts:
        say("reading parts of the data: patterns, one tensor, one archive member")
        paths.make_repository(base / "parts", size)
        parts = Mounting(base / "parts")
        try:
            partial_reads = paths.measure(parts, size, runs, median_spread)
        finally:
            with contextlib.suppress(DriverError):
                parts.unmount()
            api.stop()
    bytes_of = {kind: sum((repo / n).stat().st_size for n in names_of(kind, names)) for kind in WORKLOADS}
    return {"version": 1, "driver": driver_version(), "machine": {"cpu": platform.processor(), "system": platform.platform()},
            "quick": size == w.QUICK, "paths": partial_reads, "runs": runs, "seed": w.SEED, "mounts": mounts, "bytes": bytes_of,
            "cache_verify": " set by ".join(config.repeat_check(config.load())),
            "raw": {"seconds": raw, "first_byte_ms": first, "random_4k_ms": latency, "mount_ms": mount_ms, "files_per_s": readers},
            "throughput_mb_s": {kind: {way: median_spread([bytes_of[kind] / 1e6 / v for v in values])
                                       for way, values in by_way.items() if values} for kind, by_way in raw.items()},
            "first_byte_ms": {way: median_spread(v) for way, v in first.items() if v},
            "random_4k_ms": {way: median_spread(v) for way, v in latency.items() if v},
            "mount_ms": median_spread(mount_ms) if mount_ms else None,
            "files_per_s": {count: median_spread(v) for count, v in readers.items()},
            "runtime": None if mounting is None else usage(mounting.used),
            "idle_av_ms": idle_overhead(repo, runs)}


def usage(samples: list[dict[str, float]]) -> dict[str, float | None] | None:
    """CPU, memory, cache and transfer figures over every runtime of one benchmark."""
    if not samples:
        return None
    total = {name: sum(s[name] for s in samples) for name in ("cpu_s", *COUNTED)}
    served = total["served_bytes_total"]
    asked = total["cache_hits_total"] + total["cache_misses_total"]
    return {"cpu_s_per_gb": round(total["cpu_s"] / (served / 1e9), 3) if served else None,
            "peak_memory_mb": max(s["memory_mb"] for s in samples),
            "cache_hit_rate": round(total["cache_hits_total"] / asked, 3) if asked else None,
            "served_mb": round(served / 1e6, 1), "fetched_mb": round(total["fetched_bytes_total"] / 1e6, 1)}


def idle_overhead(repo: Path, runs: int) -> dict[str, dict[str, float]]:
    """`av --version` and `av status` with the Driver installed and not running."""
    found: dict[str, dict[str, float]] = {}
    for name, args in (("version", ["--version"]), ("status", ["status"])):
        command = [sys.executable, "-c", "from av_cli.main import cli; cli()", *args]
        run = partial(subprocess.run, command, cwd=repo, capture_output=True, check=False, stdin=subprocess.DEVNULL)
        found[name] = median_spread([w.timed(run) * 1000 for _ in range(runs)])
    return found


def benchmark(quick: bool = False, runs: int | None = None, say: Callable[[str], None] = lambda _text: None,
              plan_data: bool = False) -> dict[str, Any]:
    size = w.QUICK if quick else w.PLAN if plan_data else w.FULL
    with w.scratch() as base:
        mounts = any(api.filesystem_drivers().values())
        return measure(base, size, runs or (3 if quick else 10), mounts, say)

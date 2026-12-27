#!/usr/bin/env python3
"""The cache fabric with 1 to 5 nodes: each node is a process of its own on this computer, the registry is a source that
sends at a set rate. Three passes over the same objects, each by a node that has not read them yet: from the registry, from the group, and
(with three nodes or more) after another node has died.

    python scripts/driver_bench_fabric.py [--nodes 1,2,3,4,5] [--mbps 100] [--objects 32] [--json FILE]
Everything lies in a scratch folder that is deleted at the end."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

from av_driver.bench import workloads as w
from av_driver.cache.store import Cache
from av_driver.core.files import driver_home
from av_driver.fabric import client, group
from av_driver.peer import store
from av_sdk import storage

MB = 1 << 20
OBJECT_BYTES = 4 * MB
SERVE = """
import sys
from av_driver.core import state
from av_driver.fabric import service
state.enable(["fabric"])
host = service.Host()
assert host.tick(now=0.0), host.problem
print("listening", flush=True)
sys.stdin.read()
host.stop()
"""


class Registry(storage.ObjectSource):
    """Holds the objects and sends them no faster than `mbps`; counts what it sends."""

    def __init__(self, data: dict[str, bytes], mbps: float) -> None:
        self.data, self.rate, self.sent = data, mbps * MB, 0

    def capabilities(self):
        return storage.Capabilities(range_reads=False, batch_download=False, resume=False, compressed_objects=False, local=False)

    def read(self, digest, start=0, end=None, cancel=None) -> Iterator[bytes]:
        blob = self.data[digest][start:end]
        time.sleep(len(blob) / self.rate)
        self.sent += len(blob)
        yield blob


def address() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


def listen(home: Path) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, "-c", SERVE], env={**os.environ, "AV_DRIVER_HOME": str(home)},
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    if process.stdout.readline().strip() != "listening":
        process.kill()
        raise RuntimeError(f"a node did not start: {home.name}")
    return process


def end(process: subprocess.Popen) -> None:
    process.stdin.close()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:  # pragma: no cover - a node that hangs on its way out
        process.kill()
        process.wait(10)
    process.stdout.close()


def one_pass(registry: Registry, project: str, commit: str) -> dict[str, float]:
    before = registry.sent
    reader = client.Shared(registry, project, commit)
    cache = Cache(driver_home() / "cache", budget_bytes=1 << 32)  # a node keeps what it reads, as the Driver does
    scratch = driver_home() / "bench-read"
    try:
        started = time.perf_counter()
        for digest in registry.data:
            with open(scratch, "wb") as out:
                out.writelines(reader.read(digest))
            cache.adopt(scratch, digest, "bench", move=True)  # refuses bytes that do not match
    finally:
        cache.close()
    for thread in reader.giving:
        thread.join(30)
    return {"seconds": round(time.perf_counter() - started, 3), "from_registry_mb": round((registry.sent - before) / MB, 1)}


def measure(base: Path, count: int, objects: int, mbps: float, object_bytes: int = OBJECT_BYTES, settle: float = 1.0) -> dict:
    rng = random.Random(w.SEED)
    repo = base / f"repo-{count}"
    repo.mkdir(parents=True)
    blobs = [rng.randbytes(object_bytes) for _ in range(objects)]
    for number, blob in enumerate(blobs):
        (repo / f"part{number:03}.bin").write_bytes(blob)
    for args in (["init", "--mode", "local", "--yes", "--no-repl"], ["add", "."], ["commit", "-m", "fabric", "--no-upload"]):
        w.av(repo, *args)
    repository = storage.open_repository(repo)
    project, commit = repository.project_id, repository.resolve("HEAD").commit
    registry = Registry({hashlib.sha256(blob).hexdigest(): blob for blob in blobs}, mbps)
    homes = [base / f"nodes-{count}" / f"node{number}" for number in range(count)]
    addresses = [address() for _ in homes]
    processes: list[subprocess.Popen] = []

    def at(number: int) -> None:
        os.environ["AV_DRIVER_HOME"] = str(homes[number])

    try:
        at(0)
        group.create("node0", addresses[0], copies=min(2, count))
        store.share(project, str(repo))
        processes.append(listen(homes[0]))
        for number in range(1, count):
            at(0)
            token = group.new_token()
            at(number)
            client.join(token, f"node{number}", addresses[number])
            processes.append(listen(homes[number]))
        for number in range(count):
            at(number)
            client.heartbeat()
        at(0)
        found = {"first": one_pass(registry, project, commit)}
        time.sleep(settle)  # copies travel to their home nodes in the background
        if count > 1:
            at(1)
            found["another_node"] = one_pass(registry, project, commit)
        if count > 2:
            processes[1].kill()
            at(2)
            found["one_node_lost"] = one_pass(registry, project, commit)
        return found
    finally:
        for process in processes:
            end(process)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nodes", default="1,2,3,4,5")
    parser.add_argument("--mbps", type=float, default=100, help="what the registry sends per second, in MB")
    parser.add_argument("--objects", type=int, default=32, help="objects of 4 MiB")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    with w.scratch() as base:
        results = {count: measure(base, count, args.objects, args.mbps) for count in (int(n) for n in args.nodes.split(","))}
    print("| Nodes | First node, from the registry, s | Another node, s (registry MB) | A third after one died, s (registry MB) |")
    print("|---|---|---|---|")
    for count, found in results.items():
        cells = [f"{found['first']['seconds']}"]
        for name in ("another_node", "one_node_lost"):
            entry = found.get(name)
            cells.append("-" if entry is None else f"{entry['seconds']} ({entry['from_registry_mb']})")
        print(f"| {count} | " + " | ".join(cells) + " |")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

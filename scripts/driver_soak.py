#!/usr/bin/env python3
"""Soak test of AV Driver: random mounts, reads, edits, commits, damage and a killed runtime, checking every byte.

Works in a scratch repository with a Driver folder of its own, so the user's cache, mounts and registry are never
touched. Needs a filesystem driver (FUSE, Dokany or ProjFS). ProjFS mounts are read-only, so its run has no edits.

    python scripts/driver_soak.py --minutes 30 [--adapter dokany|projfs|fuse] [--core native|python] [--seed N] [--json FILE]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import signal
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path


def _written(path: Path) -> int:
    """When the file was last written; 0 while there is none."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


class Soak:
    def __init__(self, base: Path, seed: int, adapter: str | None = None) -> None:
        from av_driver.bench import workloads as w

        self.w, self.base, self.rng = w, base, random.Random(seed)
        self.adapter = None if adapter == "fuse" else adapter  # FUSE is the default of its platforms
        self.repo = base / "repo"
        self.done: Counter[str] = Counter()
        self.branches = 0
        self.mounted = 0

    def fail(self, message: str) -> None:
        raise AssertionError(f"after {sum(self.done.values())} actions: {message}")

    def prepare(self) -> None:
        w = self.w
        w.make_repository(self.repo, w.Size(small_files=60, large_mb=12, tensors=6, tensor_mb=1, random_reads=0))
        self.files = {name: (self.repo / name).read_bytes() for name in w.files_of(self.repo)}

    # -- actions --------------------------------------------------------------------------------------------------

    def _mount(self, mode: str = "read-only") -> str:
        from av_driver import api

        self.mounted += 1
        point = self.base / f"m{self.mounted}"
        point.mkdir(exist_ok=True)
        return str(api.mount(str(point), repo_root=str(self.repo), repo=str(self.repo), ref="main", mode=mode,
                             adapter=self.adapter)["path"])

    def _check(self, root: Path, name: str, expected: bytes) -> None:
        offset = self.rng.randrange(max(1, len(expected)))
        length = self.rng.choice((1, 4096, 65536, 1 << 20, len(expected)))
        with open(root / name, "rb") as handle:
            handle.seek(offset)
            got = handle.read(length)
        if got != expected[offset:offset + length]:
            self.fail(f"wrong bytes in {name} at {offset}+{length}")

    def read(self) -> None:
        from av_driver import api

        point = self._mount()
        for _ in range(self.rng.randrange(1, 30)):
            name = self.rng.choice(sorted(self.files))
            self._check(Path(point), name, self.files[name])
        name = self.rng.choice(sorted(self.files))
        if hashlib.sha256((Path(point) / name).read_bytes()).digest() != hashlib.sha256(self.files[name]).digest():
            self.fail(f"{name} differs from the commit")
        api.unmount(point)

    def edit(self) -> None:
        """An overlay against a plain dictionary; then committed to a branch of its own, or discarded."""
        from av_driver import api
        from av_sdk import storage

        point = self._mount("overlay")
        root, model = Path(point), dict(self.files)
        for number in range(self.rng.randrange(1, 12)):
            kind = self.rng.choice(("write", "new", "patch", "delete", "rename"))
            name = self.rng.choice(sorted(model))
            if kind == "write":
                model[name] = self.rng.randbytes(self.rng.randrange(0, 20000))
                (root / name).write_bytes(model[name])
            elif kind == "new":
                name = f"new-{self.mounted}-{number}.bin"
                model[name] = self.rng.randbytes(self.rng.randrange(0, 20000))
                (root / name).write_bytes(model[name])
            elif kind == "patch" and model[name]:
                at = self.rng.randrange(len(model[name]))
                with open(root / name, "r+b") as handle:
                    handle.seek(at)
                    handle.write(b"soak")
                model[name] = model[name][:at] + b"soak" + model[name][at + 4:]
            elif kind == "delete" and len(model) > 5:
                (root / name).unlink()
                del model[name]
            elif kind == "rename":
                target = f"moved-{self.mounted}-{number}.bin"
                os.rename(root / name, root / target)
                model[target] = model.pop(name)
            if name in model:
                self._check(root, name, model[name])
        if self.rng.random() < 0.5:
            self.done["discard"] += 1
            api.unmount(point, discard=True)
            return
        if model == self.files:
            api.unmount(point, discard=True)
            return
        self.branches += 1
        branch = f"soak-{self.branches}"
        api.overlay_commit(point, f"soak {self.branches}", branch=branch)
        api.unmount(point, discard=True)
        found = storage.open_repository(self.repo).resolve(branch)
        if set(found.files) != set(model):
            self.fail(f"{branch} holds other paths than the edited folder")
        for name, entry in found.files.items():
            if entry.size != len(model[name]):
                self.fail(f"{branch}:{name} has another size than what was written")
        self.done["commit"] += 1

    def damage(self) -> None:
        """A changed byte in a stored object: the read fails or is right, never wrong."""
        from av_driver import api

        objects = sorted(p for p in (self.repo / ".av" / "objects").rglob("*") if p.is_file() and p.stat().st_size > 4000)
        victim = self.rng.choice(objects)
        original = victim.read_bytes()
        api.stop()
        at = self.rng.randrange(len(original))
        os.chmod(victim, 0o600)
        victim.write_bytes(original[:at] + bytes([original[at] ^ 0xFF]) + original[at + 1:])
        try:
            point = self._mount()
            for name, expected in self.files.items():
                try:
                    got = (Path(point) / name).read_bytes()
                except OSError:
                    self.done["refused read"] += 1
                    continue
                if got != expected:
                    self.fail(f"damaged data was served as {name}")
            api.unmount(point)
        finally:
            api.stop()
            victim.write_bytes(original)

    def kill(self) -> None:
        """The runtime dies with a mount up; the next start repairs what is left."""
        from av_driver import api
        from av_driver.core import ipc, safemode

        point = self._mount()
        name = self.rng.choice(sorted(self.files))
        self._check(Path(point), name, self.files[name])
        found = ipc.read_endpoint()
        if found is None:
            self.fail("a mount is up and no runtime is recorded")
            return
        before = _written(safemode.path())
        os.kill(int(found["pid"]), signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
        # the watchdog, a process of its own, records the crash; under load that takes a while
        late = time.monotonic() + 120
        while _written(safemode.path()) == before:
            if time.monotonic() > late:
                self.fail("the watchdog did not record the crash")
            time.sleep(0.2)
        time.sleep(2)
        api.doctor(fix=True)
        if api.safe_mode()["safe"]:  # three crashes in ten minutes: what only the user may leave
            self.done["safe mode"] += 1
            api.safe_mode("leave")

    def replay(self) -> None:
        """Every recorded step of the cache is one the model allows: nothing was served that had not been checked."""
        from av_driver.core import trace

        record = self.base / "trace.jsonl"
        if not record.is_file():
            return  # an installed Driver does not record; a source checkout does
        with open(record, encoding="utf-8") as lines:
            broken = trace.check(lines)
        if broken:
            self.fail(f"the record breaks the serving rule: {broken[:3]}")
        self.done["traced steps"] += sum(1 for _ in open(record, encoding="utf-8"))

    # -- the run --------------------------------------------------------------------------------------------------

    def run(self, minutes: float, say=print) -> dict:
        from av_driver import api

        self.prepare()
        api.enable(["core", "io", "security", "cache", "data", "fs"])
        actions = [(self.read, 6), (self.edit, 4), (self.damage, 1), (self.kill, 1)]
        if self.adapter == "projfs":  # read-only: more reads, damage and kills instead of edits
            actions = [(self.read, 8), (self.damage, 2), (self.kill, 2)]
        end, reported = time.monotonic() + minutes * 60, time.monotonic()
        try:
            while time.monotonic() < end or any(not self.done[a.__name__] for a, _ in actions):
                action = self.rng.choices([a for a, _ in actions], [weight for _, weight in actions])[0]
                action()
                self.done[action.__name__] += 1
                if time.monotonic() - reported > 60:
                    reported = time.monotonic()
                    say(f"{dict(self.done)}")
            left = api.mounts()
            if left:
                self.fail(f"mounts were left over: {left}")
        finally:
            api.stop()
        leftovers = [str(p) for p in (self.base / "home" / "driver").rglob("*.partial")]
        if leftovers:
            self.fail(f"partial files were left over: {leftovers[:5]}")
        self.w.av(self.repo, "fsck")
        self.replay()
        return {"actions": dict(self.done), "minutes": minutes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--adapter", choices=("dokany", "projfs", "fuse"), default=None)
    parser.add_argument("--core", choices=("native", "python"), default=None)
    args = parser.parse_args(argv)
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1 << 31)
    print(f"seed {seed}", flush=True)
    base = Path(tempfile.mkdtemp(prefix="av-soak-"))
    before = {name: os.environ.get(name) for name in ("AV_DRIVER_HOME", "AV_DRIVER_TRACE", "AV_DRIVER_CORE")}
    os.environ["AV_DRIVER_HOME"] = str(base / "home" / "driver")
    os.environ["AV_DRIVER_TRACE"] = str(base / "trace.jsonl")  # what the Driver did, replayed against the proven models
    if args.core:
        os.environ["AV_DRIVER_CORE"] = args.core
    try:
        result = Soak(base, seed, args.adapter).run(args.minutes, say=lambda text: print(text, flush=True))
    except BaseException:
        print(f"FAILED with seed {seed}; the scratch folder is kept: {base}", file=sys.stderr)
        raise
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    print(json.dumps(result))
    if args.json:
        args.json.write_text(json.dumps({**result, "seed": seed}), encoding="utf-8")
    shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

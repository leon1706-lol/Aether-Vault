#!/usr/bin/env python3
"""Kill or freeze the Driver's runtime under load, again and again: the folder must come free by itself and no change
may be lost. Uses a scratch repository and a Driver folder of its own. Needs a filesystem driver (FUSE or Dokany).

    python scripts/watchdog_drill.py --rounds 100 [--seed N]
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LIMIT = 10.0  # seconds after a dead runtime
HUNG_LIMIT = 8.0 + LIMIT  # a frozen one is only known to be frozen after eight silent checks

# Reads the mounted folder until reading fails or the folder is gone. It runs apart from the drill: a read that hangs
# must not hang the one who measures.
READER = """
import sys, time
from pathlib import Path
root = Path(sys.argv[1])
while True:
    try:
        files = [p for p in root.rglob("*") if p.is_file() and ".av-provenance" not in p.parts]
        if not files:
            break
        for path in files:
            path.read_bytes()
    except OSError:
        break
"""


def freeze(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
        ctypes.windll.ntdll.NtSuspendProcess(handle)
        kernel.CloseHandle(handle)
    else:
        os.kill(pid, signal.SIGSTOP)


def left_over(killed: int) -> str:
    """What the repair left behind, said at the failure: the scratch folder of a CI runner is gone afterwards."""
    from av_driver import api
    from av_driver.core import ipc, runtime

    endpoint = ipc.read_endpoint() or {}
    owner = int(endpoint.get("pid", 0))
    try:
        log = runtime.log_path().read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
    except OSError:
        log = []
    return "\n".join([f"killed {killed}, endpoint names {owner}, that process is alive: {bool(owner) and runtime.pid_alive(owner)}",
                      f"files: {sorted(p.name for p in ipc.run_dir().iterdir())}", f"safe mode: {api.safe_mode()}", *log])


def drill(base: Path, rounds: int, seed: int, say=print) -> dict:
    from av_driver import api
    from av_driver.bench import workloads as w
    from av_driver.core import ipc

    rng, repo = random.Random(seed), base / "repo"
    w.make_repository(repo, w.Size(small_files=40, large_mb=4, tensors=2, tensor_mb=1, random_reads=0))
    api.enable(["core", "io", "security", "cache", "data", "fs"])
    point = base / "m"
    point.mkdir()
    written: dict[str, bytes] = {}
    worst = {"killed": 0.0, "frozen": 0.0}
    for number in range(1, rounds + 1):
        api.mount(str(point), repo_root=str(repo), repo=str(repo), ref="main", mode="overlay")
        for name, data in written.items():
            if (point / name).read_bytes() != data:
                raise AssertionError(f"round {number}: {name} was lost or changed by the round before")
        name, data = f"round-{number}.bin", rng.randbytes(rng.randrange(1, 200_000))
        with open(point / name, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        written[name] = data
        reader = subprocess.Popen([sys.executable, "-c", READER, str(point)])
        time.sleep(rng.uniform(0.2, 2.0))
        found = ipc.read_endpoint()
        if found is None:
            raise AssertionError("a mount is up and no runtime is recorded")
        how = "frozen" if rng.random() < 0.3 else "killed"
        pid, began = int(found["pid"]), time.monotonic()
        if how == "frozen":
            freeze(pid)
        else:
            os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
        try:
            reader.wait(HUNG_LIMIT if how == "frozen" else LIMIT)
        except subprocess.TimeoutExpired:
            reader.kill()
            raise AssertionError(f"round {number}: the folder was still stuck {time.monotonic() - began:.0f}s after the runtime was {how}") from None
        worst[how] = max(worst[how], time.monotonic() - began)
        deadline = time.monotonic() + LIMIT
        while api.status().get("running") or ipc.read_endpoint() is not None:  # the watchdog's repair ends by clearing this
            if time.monotonic() > deadline:
                raise AssertionError(f"round {number}: the dead runtime was not cleared away\n{left_over(pid)}")
            time.sleep(0.2)
        if api.safe_mode()["safe"]:
            api.safe_mode("leave")
        if number % 10 == 0:
            say(f"{number} rounds, slowest release: {worst}")
    api.stop()
    return {"rounds": rounds, "slowest": {k: round(v, 1) for k, v in worst.items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1 << 31)
    print(f"seed {seed}", flush=True)
    base = Path(tempfile.mkdtemp(prefix="av-drill-"))
    before = os.environ.get("AV_DRIVER_HOME")
    os.environ["AV_DRIVER_HOME"] = str(base / "home" / "driver")
    try:
        result = drill(base, args.rounds, seed, say=lambda text: print(text, flush=True))
    except BaseException:
        print(f"FAILED with seed {seed}; the scratch folder is kept: {base}", file=sys.stderr)
        raise
    finally:
        if before is None:
            del os.environ["AV_DRIVER_HOME"]
        else:
            os.environ["AV_DRIVER_HOME"] = before
    print(result)
    shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

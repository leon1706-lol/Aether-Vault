#!/usr/bin/env python3
"""Measures what a restructuring must not make slower: how long `av` takes to start and to run its daily commands,
the memory it needs, and how many requests the server answers. Medians of several runs.

    python scripts/speed_baseline.py --files 1000,100000 --out development/phase88-speed.json
    python scripts/speed_baseline.py --database postgresql+asyncpg://... --redis redis://... --out speed.json

Commands run from this checkout, in a throwaway folder, with their own home and no registry."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NO_REGISTRY = "http://127.0.0.1:9"
# A virtual environment's python.exe on Windows only starts the real one, whose memory would then go unseen.
PYTHON = getattr(sys, "_base_executable", sys.executable) if os.name == "nt" else sys.executable
PACKAGES = sysconfig.get_paths()["purelib"]


def peak_megabytes(process: subprocess.Popen) -> float:
    """The largest memory a finished child held. Call `process.wait()` first on Windows; on Unix this waits."""
    if os.name == "nt":  # pragma: no cover - the Windows test job
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "peak", "now", "paged_peak", "paged", "nonpaged_peak", "nonpaged", "pagefile", "pagefile_peak")]

        counters = Counters(cb=ctypes.sizeof(Counters))
        ctypes.WinDLL("psapi").GetProcessMemoryInfo(  # our own handle: others set their types on the shared one
            
            wintypes.HANDLE(int(process._handle)),  # type: ignore[attr-defined]
            ctypes.byref(counters), counters.cb)
        return counters.peak / 1048576
    _, status, usage = os.wait4(process.pid, 0)  # pragma: no cover - the Linux and macOS test jobs
    process.returncode = os.waitstatus_to_exitcode(status)  # pragma: no cover - as above
    return usage.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024)  # pragma: no cover - as above


def measure(arguments: list[str], cwd: Path, env: dict) -> tuple[float, float]:
    """(seconds, peak MB) of one `av` command; raises if it fails."""
    with tempfile.TemporaryFile() as errors:
        start = time.perf_counter()
        process = subprocess.Popen([PYTHON, "-m", "av_cli.main", *arguments], cwd=cwd, env=env,
                                   stdout=subprocess.DEVNULL, stderr=errors)
        if os.name == "nt":  # pragma: no cover - the Windows test job
            process.wait()
        peak = peak_megabytes(process)
        seconds = time.perf_counter() - start
        if process.returncode:
            errors.seek(0)
            raise RuntimeError(f"av {' '.join(arguments)}: {errors.read().decode(errors='replace')[-800:]}")
    return seconds, peak


def command_env(home: Path) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.startswith("AV_")}
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        env[name] = str(home)
    env.update(AV_NO_DAEMON="1", PYTHONPATH=os.pathsep.join((str(ROOT / "python"), PACKAGES)), PYTHONIOENCODING="utf-8")
    return env


def make_tree(folder: Path, files: int) -> None:
    for number in range(files):
        if number % 100 == 0:
            (folder / f"data/{number // 100}").mkdir(parents=True, exist_ok=True)
        (folder / f"data/{number // 100}/{number}.csv").write_bytes(b"x,y\n%d,%d\n" % (number, number))


def repository_figures(files: int, runs: int, work: Path) -> dict:
    """Seconds and MB of init's followers on a tree of `files` small files; a new repository for every run."""
    env = command_env(work / "home")
    repo = work / f"repo-{files}"
    repo.mkdir()
    make_tree(repo, files)
    samples: dict[str, list[tuple[float, float]]] = {}
    for _ in range(runs):
        shutil.rmtree(repo / ".av", ignore_errors=True)
        measure(["init", "--mode", "local", "--yes", "--no-repl"], repo, env)
        config = repo / ".av" / "config"
        config.write_bytes(json.dumps(dict(json.loads(config.read_bytes()), remote_url=NO_REGISTRY)).encode())
        for name, arguments in (("add", ["add", "data"]), ("commit", ["commit", "-m", "first", "--no-upload"]),
                                ("status", ["status"]), ("log", ["log"])):
            samples.setdefault(name, []).append(measure(arguments, repo, env))
    return {name: _median(values) for name, values in samples.items()}


def start_figures(runs: int, work: Path) -> dict:
    env = command_env(work / "home")
    return _median([measure(["--version"], work, env) for _ in range(runs)])


def _median(values: list[tuple[float, float]]) -> dict:
    return {"seconds": round(statistics.median(s for s, _ in values), 3),
            "peak_mb": round(statistics.median(m for _, m in values), 1)}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextlib.contextmanager
def serve(command: list[str], env: dict, url: str, wait: float = 60.0):
    """Runs a server until the block ends; it is ready when `url` answers."""
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                urllib.request.urlopen(url, timeout=2).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"no answer from {url}") from None
                time.sleep(0.2)
        yield process
    finally:
        process.terminate()
        process.wait(timeout=30)


def requests_per_second(url: str, count: int) -> float:
    start = time.perf_counter()
    for _ in range(count):
        with urllib.request.urlopen(url, timeout=30) as answer:
            answer.read()
    return round(count / (time.perf_counter() - start), 1)


def server_figures(database: str, redis: str, runs: int, work: Path, count: int = 300) -> dict:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = command_env(work / "home")
    env.update(DATABASE_URL=database, REDIS_URL=redis, AV_DATA_DIR=str(work / "server"),
               PYTHONPATH=os.pathsep.join((str(ROOT / "python"), PACKAGES)))
    command = [PYTHON, "-m", "uvicorn", "av_server.server:app", "--port", str(port)]
    with serve(command, env, f"{base}/api/health"):
        return {path: statistics.median(requests_per_second(base + path, count) for _ in range(runs))
                for path in ("/api/health", "/api/refs", "/api/commits")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", default="1000", help="sizes of the trees, comma separated")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--database", help="an empty test database; adds the server figures")
    parser.add_argument("--redis", default="redis://127.0.0.1:6379/1")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="av-speed-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        (work / "home").mkdir()
        figures = {"machine": f"{platform.system()} {platform.machine()} Python {platform.python_version()}",
                   "runs": options.runs, "start": start_figures(options.runs, work), "files": {}}
        for size in options.files.split(","):
            figures["files"][size] = repository_figures(int(size), options.runs, work)
        if options.database:
            figures["requests_per_second"] = server_figures(options.database, options.redis, options.runs, work)
    options.out.write_bytes((json.dumps(figures, indent=1) + "\n").encode("utf-8"))
    print(json.dumps(figures, indent=1))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())

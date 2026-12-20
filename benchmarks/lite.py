"""`av benchmark --lite`: absolute footprint, start-up, memory and throughput budgets for a real AV Lite install.

The budgets in lite_budgets.json hold on the machine named there; anywhere else the numbers are only recorded."""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
import venv
from pathlib import Path

from .fixtures import bf16_weights, make_safetensors

ROOT = Path(__file__).resolve().parents[1]
BUDGETS = Path(__file__).with_name("lite_budgets.json")
MB = 1024 * 1024

#: metric -> unit. Lower is always better.
METRICS = {
    "footprint_mb": "MB", "cold_version_ms": "ms", "cold_status_ms": "ms", "warm_status_ms": "ms",
    "extra_processes": "", "peak_rss_mb": "MB", "add_commit_s": "s", "restore_s": "s",
}

# Every outgoing connection fails: a local cycle must not need the network. The process reports its own peak memory,
# since a virtualenv's python.exe on Windows is only a stub in front of the real one.
_OFFLINE = """
import socket, sys
def refuse(*a, **k):
    raise AssertionError("AV Lite opened a network connection")
socket.socket.connect = socket.socket.connect_ex = refuse
def peak():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ("peak", "working", "a", "b", "c", "d", "pagefile", "peakfile")]
        counters = Counters(cb=ctypes.sizeof(Counters))
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
        return counters.peak
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
from av_cli.main import run
sys.argv = ["av", *sys.argv[1:]]
try:
    run()
finally:
    sys.stderr.write("PEAK %d\\n" % peak())
"""

_FOOTPRINT = """
import importlib.metadata as md, re
from packaging.requirements import Requirement
seen, todo, total = set(), ["aether-vault-lite"], 0
while todo:
    name = re.sub(r"[-_.]+", "-", todo.pop()).lower()
    if name in seen:
        continue
    seen.add(name)
    try:
        dist = md.distribution(name)
    except md.PackageNotFoundError:
        continue
    total += sum(p.locate().stat().st_size for p in dist.files or () if p.locate().is_file())
    for text in dist.requires or ():
        need = Requirement(text)
        if need.marker is None or need.marker.evaluate({"extra": ""}):
            todo.append(need.name)
print(total)
"""


class Install:
    """A Lite virtualenv and the environment its commands run in."""

    def __init__(self, path: Path, home: Path):
        bin_dir = path / ("Scripts" if os.name == "nt" else "bin")
        self.python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        self.av = bin_dir / ("av.exe" if os.name == "nt" else "av")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("AV_", "PYTHON"))}
        self.env.update(HOME=str(home), USERPROFILE=str(home), AV_CLIENT_EDITION="lite", AV_NO_UPDATE_CHECK="1",
                        PYTHONUTF8="1")

    def run(self, cwd: Path, *args: str) -> float:
        """Seconds one real `av` command takes."""
        started = time.perf_counter()
        done = subprocess.run([str(self.av), *args], cwd=cwd, env=self.env, capture_output=True, timeout=900)
        elapsed = time.perf_counter() - started
        if done.returncode:
            raise RuntimeError(f"av {' '.join(args)}: {done.stderr.decode(errors='replace')[-800:]}")
        return elapsed

    def offline(self, cwd: Path, *args: str) -> tuple[float, float]:
        """(seconds, peak memory in MB) of one command in the process that does the work, network refused."""
        started = time.perf_counter()
        done = subprocess.run([str(self.python), "-c", _OFFLINE, *args], cwd=cwd, env=self.env, capture_output=True,
                              timeout=900)
        elapsed = time.perf_counter() - started
        errors = done.stderr.decode(errors="replace")
        if done.returncode:
            raise RuntimeError(f"av {' '.join(args)}: {errors[-800:]}")
        return elapsed, int(errors.rsplit("PEAK ", 1)[1]) / MB


def make_install(work: Path, existing: Path | None) -> Path:
    if existing:
        return existing
    target = work / "venv"
    venv.create(target, with_pip=True)
    python = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run([str(python), "-m", "pip", "install", "-q", str(ROOT)], check=True)
    return target


def make_workloads(work: Path, scale: float) -> dict[str, Path]:
    tree = work / "tree"
    for i in range(max(1, int(1000 * scale))):
        path = tree / f"pkg{i % 20}" / f"module_{i}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"VALUE_{i} = {i}\n" * 20)
    checkpoint = work / "checkpoint"
    checkpoint.mkdir()
    size = int(2048 * MB * scale / 64)
    make_safetensors(checkpoint / "model.safetensors", {f"layer.{i}": bf16_weights(size, i) for i in range(64)})
    dataset = work / "dataset"
    dataset.mkdir()
    for i in range(10):
        (dataset / f"shard_{i}.bin").write_bytes(os.urandom(int(50 * MB * scale)))
    return {"tree": tree, "checkpoint": checkpoint, "dataset": dataset}


def _fresh(install: Install, source: Path, repo: Path) -> Path:
    shutil.rmtree(repo, ignore_errors=True)
    shutil.copytree(source, repo)
    install.run(repo, "init", "--yes")
    return repo


def measure(install: Install, loads: dict[str, Path], work: Path) -> dict[str, float]:
    """One complete run of every metric."""
    footprint = subprocess.run([str(install.python), "-c", _FOOTPRINT], capture_output=True, check=True)
    result = {"footprint_mb": int(footprint.stdout) / MB}

    tree = _fresh(install, loads["tree"], work / "repo-tree")
    install.run(tree, "add", ".")
    install.run(tree, "commit", "-m", "tree")
    result["cold_version_ms"] = install.run(tree, "--version") * 1000
    shutil.rmtree(tree / ".av" / "cache", ignore_errors=True)
    result["cold_status_ms"] = install.run(tree, "status") * 1000
    result["warm_status_ms"] = statistics.median(install.run(tree, "status") for _ in range(5)) * 1000
    result["extra_processes"] = len(list(Path(install.env["HOME"]).rglob("daemon*.json")))

    model = _fresh(install, loads["checkpoint"], work / "repo-model")
    add_s, add_mb = install.offline(model, "add", ".")
    commit_s = install.run(model, "commit", "-m", "checkpoint")
    result["add_commit_s"] = add_s + commit_s
    (model / "model.safetensors").unlink()
    restore_s, restore_mb = install.offline(model, "restore", "--source", "HEAD", "model.safetensors")
    result["restore_s"] = restore_s

    data = _fresh(install, loads["dataset"], work / "repo-data")
    peaks = [add_mb, restore_mb, install.offline(data, "add", ".")[1],
             install.offline(data, "commit", "-m", "data")[1]]
    result["peak_rss_mb"] = max(peaks)
    for command in (("status",), ("log",), ("fsck",), ("gc", "--local", "--dry-run")):
        install.offline(data, *command)
    return result


def run(runs: int = 5, existing: Path | None = None, scale: float = 1.0) -> dict[str, float]:
    """The median of `runs` complete runs."""
    with tempfile.TemporaryDirectory(prefix="av-lite-bench-") as folder:
        work = Path(folder)
        (work / "home").mkdir()
        install = Install(make_install(work, existing), work / "home")
        loads = make_workloads(work / "loads", scale)
        samples = [measure(install, loads, work) for _ in range(runs)]
    return {name: round(statistics.median(s[name] for s in samples), 2) for name in METRICS}


def over_budget(values: dict[str, float], budgets: dict) -> list[str]:
    return [f"{name}: {values[name]} {METRICS[name]} > {limit}".replace("  ", " ")
            for name, limit in budgets["budgets"].items() if values[name] > limit]


def report(values: dict[str, float], budgets: dict) -> str:
    rows = [f"| {name} | {values[name]} {METRICS[name]} | {budgets['budgets'].get(name, '-')} |" for name in METRICS]
    return "\n".join(["| Metric | Measured | Budget |", "|---|---|---|", *rows])


def load_budgets() -> dict:
    return json.loads(BUDGETS.read_text(encoding="utf-8"))

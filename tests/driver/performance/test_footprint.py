"""Driver footprint limits: nothing runs while nothing is mounted, and an idle mount stays small."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from av_driver import api
from av_driver.core import runtime, state
from av_driver.fs.adapters import default_adapter
from tests.driver.filesystem.test_history import repository  # noqa: F401

BUDGETS = json.loads((Path(__file__).resolve().parents[3] / "benchmarks" / "driver_budgets.json").read_text(encoding="utf-8"))["budgets"]


def processes() -> dict[int, tuple[int, int]]:
    """pid -> (parent, private bytes) for every process."""
    if sys.platform == "win32":
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process | Select ProcessId,ParentProcessId,WorkingSetPrivate,PrivatePageCount"
                              " | ConvertTo-Json -Compress"], capture_output=True, text=True, check=True).stdout
        return {r["ProcessId"]: (r["ParentProcessId"], r["PrivatePageCount"]) for r in json.loads(out)}
    found = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            parent = int((entry / "stat").read_text().rpartition(")")[2].split()[1])
            rollup = (entry / "smaps_rollup").read_text()
        except OSError:  # it ended, or it is not ours to read
            continue
        private = sum(int(line.split()[1]) for line in rollup.splitlines() if line.startswith("Private"))
        found[int(entry.name)] = (parent, private * 1024)
    return found


def family(root: int) -> dict[int, int]:
    every = processes()
    members = {root}
    while more := {pid for pid, (parent, _) in every.items() if parent in members} - members:
        members |= more
    return {pid: every[pid][1] for pid in members if pid in every}


@pytest.mark.skipif(sys.platform == "darwin", reason="the macOS adapter is a preview")
@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_nothing_runs_until_a_mount_and_an_idle_mount_stays_small(repository, tmp_path, monkeypatch):  # noqa: F811
    for name in [n for n in os.environ if n.startswith("COVERAGE_")]:  # the footprint of the product, not of line tracing
        monkeypatch.delenv(name)
    state.enable(["fs"])
    assert runtime.running() is None  # enabled and unused: no process
    root, _ = repository
    point = tmp_path / "idle"
    point.mkdir()
    api.mount(str(point), repo=str(root))
    try:
        pid = int(runtime.running()["pid"])
        deadline = time.time() + 30
        while len(used := family(pid)) < 2 and time.time() < deadline:  # the watchdog counts too
            time.sleep(0.5)
        for _ in range(2):  # a helper that runs for a moment (a power or network query) is not part of what stays
            time.sleep(1.5)
            later = family(pid)
            used = {p: min(size, later[p]) for p, size in used.items() if p in later} | {
                p: size for p, size in later.items() if p not in used and len(used) < 2}
        total = sum(used.values()) / (1 << 20)
        print(f"idle mount: {len(used)} processes, {total:.1f} MB private")
        assert len(used) >= 2 and total <= BUDGETS["idle_mount_mb"]
    finally:
        api.unmount(str(point))
        runtime.stop_runtime()
    deadline = time.time() + 15
    while os.path.exists(point / "sub") and time.time() < deadline:
        time.sleep(0.2)
    assert runtime.running() is None

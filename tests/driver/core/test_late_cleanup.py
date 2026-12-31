"""The cleanup after a crash can run late, after a new runtime has started: it takes nothing of the new one. And what a
stalling runtime says before it is ended."""
from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from av_driver import driver_version
from av_driver.core import ipc, runtime
from av_driver.fs import manager


@pytest.fixture
def alive():
    process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    yield process.pid
    process.stdin.close()
    process.wait(20)


@pytest.fixture
def gone():
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait(20)
    return process.pid


class Adapter:
    def __init__(self) -> None:
        self.released: list[str] = []

    def unmount(self, point: str) -> None:
        self.released.append(point)


def test_only_the_mounts_of_a_runtime_that_is_gone_are_released(alive, gone):
    manager.write_records([{"id": "1", "path": "old", "runtime": gone}, {"id": "2", "path": "new", "runtime": alive},
                           {"id": "3", "path": "same", "runtime": gone}, {"id": "4", "path": "same", "runtime": alive},
                           {"id": "5", "path": "unmarked"}])
    adapter = Adapter()
    assert manager.release_stale(adapter) == ["old", "unmarked"] == adapter.released
    assert [record["id"] for record in manager.read_records()] == ["2", "4"]


@pytest.mark.parametrize("owner_lives", [True, False])
def test_the_endpoint_and_lock_of_a_newer_runtime_stay(alive, gone, owner_lives):
    owner = alive if owner_lives else gone
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    ipc.write_endpoint("nowhere", owner, driver_version())
    runtime.lock_path().write_text(str(owner), encoding="ascii")
    runtime.clear_files()
    assert (ipc.read_endpoint() is not None) is owner_lives and runtime.lock_path().exists() is owner_lives


def test_a_runtime_clears_its_own_files_when_it_ends():
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    runtime.lock_path().write_text("not a number", encoding="ascii")
    runtime.clear_files()
    assert ipc.read_endpoint() is None and not runtime.lock_path().exists()


@pytest.mark.parametrize("refusals", [3, 1000])
def test_a_file_somebody_has_open_is_removed_a_moment_later(monkeypatch, refusals):
    """Windows refuses to delete an open file; an endpoint left behind would say a dead runtime for good."""
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    real, calls = Path.unlink, []

    def busy(path, missing_ok=False):
        if path.name == "endpoint.json" and len(calls) < refusals:
            calls.append(path)
            raise PermissionError("in use")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", busy)
    runtime.clear_files()
    assert (ipc.read_endpoint() is None) is (refusals == 3) and len(calls) == min(refusals, 100)


def test_each_runtime_has_its_own_heartbeat_and_old_ones_are_cleared(alive, gone):
    ipc.run_dir().mkdir(parents=True, exist_ok=True)
    assert runtime.beat_path().name == f"heartbeat-{os.getpid()}"
    for name in (f"heartbeat-{gone}", f"heartbeat-{gone}.new", f"heartbeat-{alive}", "heartbeat-x"):
        (ipc.run_dir() / name).write_bytes(b"0 0")
    runtime.drop_old_beats()  # too new: a watchdog may still be about to read them
    assert len(list(ipc.run_dir().glob("heartbeat-*"))) == 4
    runtime.drop_old_beats(now=4e9)
    assert sorted(path.name for path in ipc.run_dir().glob("heartbeat-*")) == sorted([f"heartbeat-{alive}", "heartbeat-x"])


def test_a_lock_that_is_still_being_written_is_not_taken_over(driver_home, monkeypatch):
    """A starter has created the lock and not yet written into it: another one must not read that as abandoned."""
    import threading
    import time

    writing, go = threading.Event(), threading.Event()
    real = runtime.os.fdopen

    def slow(*args, **kwargs):
        writing.set()
        go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(runtime.os, "fdopen", slow)
    won: list[bool] = []
    first = threading.Thread(target=lambda: won.append(runtime.take_lock()))
    first.start()
    assert writing.wait(20)
    monkeypatch.setattr(runtime.os, "fdopen", real)
    second = threading.Thread(target=lambda: won.append(runtime.take_lock()))
    second.start()
    time.sleep(0.3)
    go.set()
    first.join(30)
    second.join(30)
    assert sorted(won) == [False, True]


def test_a_stalled_heartbeat_writes_down_what_every_thread_was_doing(tmp_path):
    code = ("import sys, threading, time\n"
            "from av_driver.core import runtime\n"
            "runtime.report_a_stall(True, after=0.3)\n"
            "def stuck_here(): time.sleep(1.0)\n"
            "stuck_here()\n"
            "runtime.report_a_stall(True, after=0.3)\n"
            "runtime.report_a_stall(False)\n"
            "time.sleep(0.6)\n"
            "print('done', file=sys.stderr)\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True,
                          stdin=subprocess.DEVNULL)
    assert done.stderr.count("Timeout (") == 1 and "stuck_here" in done.stderr and done.stderr.endswith("done\n")


def test_a_stderr_without_a_file_behind_it_is_no_trouble(monkeypatch):
    monkeypatch.setattr(runtime.sys, "stderr", io.StringIO())
    runtime.report_a_stall(True)
    runtime.report_a_stall(False)

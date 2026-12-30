"""Safe mode after repeated crashes, and the watchdog that releases the mounts of a dead or hung runtime."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.core import aftercrash, runtime, safemode, watchdog
from av_driver.errors import DriverError
from av_driver.fs import manager
from av_driver.rules import safemode as rule


def test_three_crashes_in_ten_minutes_and_only_the_user_leaves():
    assert not safemode.active() and safemode.record_crash("died", now=1000)["crashes"] == 1
    assert safemode.record_crash("died", now=1700)["safe"] is False  # the first one is older than ten minutes
    safemode.record_crash("died", now=1800)
    state = safemode.record_crash("hung", now=1900)
    assert state["safe"] and state["reason"] == "hung" and safemode.active()
    assert safemode.record_crash("died", now=99999)["safe"]  # a quiet day does not leave it
    with pytest.raises(DriverError) as refused:
        safemode.require("write", "an editable mount")
    assert refused.value.reason == "safe_mode"
    safemode.require("read", "reading")
    assert not safemode.leave()["safe"] and safemode.status()["crashes"] == 0
    safemode.require("write", "an editable mount")


def test_an_editable_mount_is_refused_in_safe_mode(tmp_path):
    for n in range(3):
        safemode.record_crash("died", now=1000 + n)
    (tmp_path / "p").mkdir()
    (tmp_path / "repo").mkdir()
    with pytest.raises(DriverError) as refused:
        manager.MountManager().mount({"path": str(tmp_path / "p"), "repo": {"kind": "local", "root": str(tmp_path / "repo")}, "mode": "overlay"})
    assert refused.value.reason == "safe_mode"


def test_the_command_shows_and_leaves_it():
    runner = CliRunner()
    assert "off" in runner.invoke(main.cli, ["driver", "safe-mode", "status"]).output
    for n in range(3):
        safemode.record_crash("the runtime died", now=1000 + n)
    shown = runner.invoke(main.cli, ["driver", "safe-mode", "status"]).output
    assert "ON" in shown and "the runtime died" in shown
    assert any(c["name"] == "safe mode" and not c["ok"] for c in api.doctor()["checks"])
    out = json.loads(runner.invoke(main.cli, ["--output", "json", "driver", "safe-mode", "leave"]).output)
    assert out["data"]["safe"] is False


class Manager:
    def __init__(self):
        self.mounts: int | None = 0

    def responsive(self):
        return self.mounts


class Dog:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


def test_the_heartbeat_keeps_one_watchdog_only_while_mounted():
    runtime.ipc.run_dir().mkdir(parents=True, exist_ok=True)
    started: list[Dog] = []
    table = Manager()
    beat = runtime.Heartbeat(table, lambda: started.append(Dog()) or started[-1])
    beat.beat()
    assert not started and watchdog.read_beat(runtime.beat_path()) == (1, 0)
    table.mounts = 2
    beat.beat()
    beat.beat()
    assert len(started) == 1 and watchdog.read_beat(runtime.beat_path()) == (3, 2)
    started[0].code = 1  # it died: restarted once, not for ever
    beat.beat()
    started[1].code = 1
    beat.beat()
    assert len(started) == 2
    table.mounts = None  # the mount table is stuck: the heart stops
    beat.beat()
    assert watchdog.read_beat(runtime.beat_path())[0] == 5
    table.mounts = 0
    beat.beat()
    table.mounts = 1
    beat.beat()
    assert len(started) == 3
    stop = threading.Event()
    thread = threading.Thread(target=beat.run, args=(stop, 0.01))
    thread.start()
    until = time.monotonic() + 10
    while (watchdog.read_beat(runtime.beat_path()) or (0,))[0] <= 8 and time.monotonic() < until:
        time.sleep(0.01)
    stop.set()
    thread.join()
    assert watchdog.read_beat(runtime.beat_path())[0] > 8


def test_the_watchdog_counts_unchanged_beats(tmp_path):
    beat = tmp_path / "beat"
    steps = []

    def advance(_):
        steps.append(None)
        if len(steps) <= 20:
            beat.write_bytes(f"{len(steps)} 1".encode())

    assert watchdog.watch(1, beat, sleep=advance, is_alive=lambda p: True) == "release"
    assert len(steps) == 28  # 20 moving beats, then 8 checks without movement
    assert watchdog.watch(1, beat, sleep=lambda _: None, is_alive=lambda p: False) == "release"
    beat.write_bytes(b"5 0")
    assert watchdog.watch(1, beat, sleep=lambda _: None, is_alive=lambda p: True) == "end"
    assert watchdog.read_beat(tmp_path / "nothing") is None
    assert watchdog.alive(os.getpid())
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    assert not watchdog.alive(gone.pid)
    for ok, unchanged, mounts in [(True, 0, 1), (True, 8, 1), (False, 0, 1), (True, 9, 0)]:
        assert rule.watch(ok, unchanged, mounts) == ("end" if not mounts else "release" if not ok or unchanged >= watchdog.CHECKS else "wait")


def test_a_hung_runtime_is_ended_and_its_mounts_released(tmp_path, monkeypatch):
    """A real watchdog process against a real process that never beats."""
    released = []
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        beat = tmp_path / "beat"
        beat.write_bytes(b"1 1")
        dog = subprocess.Popen([sys.executable, "-I", "-S", watchdog.__file__, str(victim.pid), str(beat), sys.executable],
                               env={**os.environ}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = dog.communicate(timeout=60)[0]
        assert dog.returncode == 0, out
        assert victim.wait(timeout=10) is not None
    finally:
        victim.kill()
    assert safemode.status()["crashes"] == 1 and "hung" in safemode.status()["reason"], out

    class Adapter:
        def unmount(self, point):
            released.append(point)
            if point == "b":
                raise OSError("busy")

    manager.write_records([{"id": "1", "path": "a"}, {"id": "2", "path": "b"}])
    assert manager.release_stale(Adapter()) == ["a", "b"] == released and manager.read_records() == []
    monkeypatch.setattr(manager, "release_stale", lambda: ["a"])
    assert aftercrash.main(["x", "died"]) == 0 and safemode.status()["crashes"] == 2


def test_a_clean_end_is_not_a_crash(monkeypatch):
    runtime.ipc.run_dir().mkdir(parents=True, exist_ok=True)
    ending = runtime.Runtime()
    ending.heart = threading.Thread(target=lambda: None)
    ending.heart.start()
    ending.shutdown()
    assert watchdog.watch(1, runtime.beat_path(), sleep=lambda _: None, is_alive=lambda p: False) == "end"


def test_beats_after_the_first_go_through_a_mapping_and_the_last_says_it_is_meant(monkeypatch):
    runtime.ipc.run_dir().mkdir(parents=True, exist_ok=True)
    table = Manager()
    beat = runtime.Heartbeat(table, Dog)
    table.mounts = 1
    beat.beat()
    for name in ("write_bytes", "write_text"):  # the calls that wait while the system is behind with other writes
        monkeypatch.setattr(runtime.Path, name, lambda *a, **k: pytest.fail("a beat wrote the file again"))
    monkeypatch.setattr(runtime.os, "replace", lambda *a: pytest.fail("a beat replaced the file again"))
    beat.beat()
    beat.beat()
    assert watchdog.read_beat(runtime.beat_path()) == (3, 1)
    beat.end()
    assert watchdog.read_beat(runtime.beat_path()) == (0, 0)


def test_a_first_beat_the_watchdog_is_in_the_way_of_is_tried_again(monkeypatch):
    runtime.ipc.run_dir().mkdir(parents=True, exist_ok=True)
    started: list[Dog] = []
    table = Manager()
    table.mounts = 1
    beat = runtime.Heartbeat(table, lambda: started.append(Dog()) or started[-1])

    def busy(*_):
        raise PermissionError("the file is open")

    with monkeypatch.context() as patched:
        patched.setattr(runtime.os, "replace", busy)
        beat.beat()
    assert not started and watchdog.read_beat(runtime.beat_path()) != (1, 1)
    beat.beat()
    assert len(started) == 1 and watchdog.read_beat(runtime.beat_path()) == (2, 1)
    beat.end()


def test_safe_mode_is_seen_when_its_file_changes_without_reading_it_at_every_call(tmp_path, monkeypatch):
    from av_driver.core import files, safemode

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    assert safemode.active() is False  # no file yet
    files.atomic_write_json(safemode.path(), {"version": 1, "safe": False, "crashes": [], "reason": None})
    reads = []
    real = safemode._load
    monkeypatch.setattr(safemode, "_load", lambda: reads.append(1) or real())
    now = [50.0]
    monkeypatch.setattr(safemode, "_clock", lambda: now[0])
    monkeypatch.setattr(safemode, "_seen", None)
    assert not safemode.active() and not safemode.active() and len(reads) == 1
    now[0] += safemode.LOOK
    assert not safemode.active() and len(reads) == 1  # looked at, unchanged, not read
    files.atomic_write_json(safemode.path(), {"version": 1, "safe": True, "crashes": [], "reason": "test"})
    assert not safemode.active()  # written by another process: seen at the next look
    now[0] += safemode.LOOK
    assert safemode.active() is True

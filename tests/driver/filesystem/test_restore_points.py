"""Restore points: going back gives that state exactly, the present one is kept, cleaning up changes no other point."""
from __future__ import annotations

import json
import os
import time

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_driver.fs.overlay import Overlay
from av_driver.fs.tree import ROOT
from av_driver.rules import restorepoint
from av_sdk import storage

from .test_checkpoints import folder, put  # noqa: F401
from .test_history import repository  # noqa: F401


def content(overlay) -> dict[str, bytes]:
    out, todo = {}, [(1, "")]
    while todo:
        ino, prefix = todo.pop()
        for name, child, kind in overlay.readdir(ino):
            if kind == "dir":
                todo.append((child, f"{prefix}{name}/"))
            else:
                handle = overlay.open(child)
                out[prefix + name] = overlay.read(handle, 0, 1 << 20)
                overlay.release(handle)
    return out


def write(overlay, name: str, data: bytes) -> None:
    handle = overlay.open(overlay.lookup(1, name), 0o2 | 0o1000)
    overlay.write(handle, 0, data)
    overlay.release(handle)


def test_nothing_to_remember_on_an_unchanged_folder(folder):  # noqa: F811
    _, overlay, _, _ = folder
    assert overlay.save_point("x") is None and overlay.points() == []


def test_going_back_gives_that_state_and_keeps_the_present_one(folder):  # noqa: F811
    _, overlay, _, _ = folder
    put(overlay, "a.bin", b"one")
    overlay.rename(overlay.lookup(1, "sub"), "note.txt", 1, "moved.txt")
    then = content(overlay)
    first = overlay.save_point("first")
    assert first and overlay.save_point("again") is None  # nothing changed since
    write(overlay, "a.bin", b"two, longer")
    put(overlay, "b.bin", b"later")
    overlay.unlink(1, "moved.txt")
    now = content(overlay)
    overlay.restore_point(first["id"], overlay.snapshot)
    assert content(overlay) == then
    before = overlay.points()[0]
    assert before["reason"] == "before restore"
    overlay.restore_point(before["id"], overlay.snapshot)
    assert content(overlay) == now


def test_a_point_survives_a_writer_that_holds_the_file_and_a_restart(folder, tmp_path):  # noqa: F811
    _, overlay, _, service = folder
    handle = put(overlay, "a.bin", b"first", keep_open=True)
    point = overlay.save_point("while open")
    overlay.write(handle, 0, b"SECOND")  # through the handle that was already open
    with pytest.raises(DriverError):
        overlay.restore_point(point["id"], overlay.snapshot)
    overlay.release(handle)
    again = Overlay(overlay.snapshot, service, overlay.root, adopt=True)
    again.restore_point(point["id"], again.snapshot)
    assert content(again)["a.bin"] == b"first"


def test_discard_keeps_a_way_back(folder):  # noqa: F811
    _, overlay, _, _ = folder
    put(overlay, "a.bin", b"precious")
    overlay.discard()
    assert "a.bin" not in content(overlay)
    point = overlay.points()[0]
    assert point["reason"] == "before discard" and point["bytes"] == 8
    overlay.restore_point(point["id"], overlay.snapshot)
    assert content(overlay)["a.bin"] == b"precious"
    with pytest.raises(DriverError):
        overlay.restore_point(99, overlay.snapshot)


def test_cleaning_up_removes_only_points_nobody_keeps(folder):  # noqa: F811
    _, overlay, _, _ = folder
    put(overlay, "a.bin", b"0")
    for n in range(12):
        write(overlay, "a.bin", str(n).encode())
        assert overlay.save_point(str(n))
    points = overlay.points()
    assert len(points) == 6 and [p["reason"] for p in points] == ["11", "10", "9", "8", "7", "6"]  # newest six, one hour
    assert len(list(overlay.files_dir.iterdir())) <= 7  # the files of removed points are gone
    overlay.restore_point(points[-1]["id"], overlay.snapshot)
    assert content(overlay)["a.bin"] == b"6"


def test_a_torn_point_file_is_ignored(folder):  # noqa: F811
    _, overlay, _, _ = folder
    put(overlay, "a.bin", b"x")
    overlay.save_point("one")
    (overlay.points_dir / "7.json").write_text("{", encoding="utf-8")
    assert [p["id"] for p in overlay.points()] == [1]


def test_retention_is_newest_then_hourly_then_daily():
    ages = [0, 1, 2, 3, 4, 5, 6, 3600, 3601, 90000, 90001]
    assert restorepoint.kept(ages, [1] * len(ages)) == [0, 1, 2, 3, 4, 5, 7, 9]
    assert restorepoint.kept([0, 1], [50, 60], budget=40) == [0]


def test_the_runtime_makes_one_every_ten_minutes_and_the_command_goes_back(repository, tmp_path, monkeypatch):  # noqa: F811
    root, _ = repository
    opened = storage.open_repository(root)
    point = tmp_path / "p"
    point.mkdir()
    manager = MountManager(wait=30)
    try:
        manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "mode": "overlay", "name": "r"})
    except DriverError as error:
        pytest.skip(f"cannot mount here: {error}")
    try:
        (point / "new.txt").write_bytes(b"data")
        manager.tick()
        assert manager.restore_points("r")["points"] == []
        manager.tick(time.time() + 601)
        assert [p["reason"] for p in manager.restore_points("r")["points"]] == ["automatic"]
        os.remove(point / "new.txt")
        listed = manager.restore_points("r", "restore", 1)["points"]
        assert listed[0]["reason"] == "before restore" and (point / "new.txt").read_bytes() == b"data"
        assert manager.restore_points("r", "create")["points"]
        with pytest.raises(DriverError):
            manager.restore_points("r", "nonsense")
    finally:
        manager.unmount_all()
    assert opened.resolve("HEAD").commit  # restore points never became commits


def test_the_command_asks_before_going_back(monkeypatch):
    from av_driver import api

    monkeypatch.setattr(api, "restore_points", lambda target, action="list", number=0: {"path": target, "points": [
        {"id": 1, "time": 0.0, "reason": "automatic", "bytes": 4}]})
    runner = CliRunner()
    for command in (["list", "x"], ["create", "x"], ["restore", "x", "--yes", "--point", "1"]):
        assert "automatic" in runner.invoke(main.cli, ["fs", "restore-point", *command]).output
    assert runner.invoke(main.cli, ["fs", "restore-point", "restore", "x"]).exit_code != 0
    out = json.loads(runner.invoke(main.cli, ["--output", "json", "fs", "restore-point", "list", "x"]).output)
    assert out["data"]["points"][0]["id"] == 1
    monkeypatch.setattr(api, "restore_points", lambda *a, **k: {"path": "x", "points": []})
    assert "No restore point" in runner.invoke(main.cli, ["fs", "restore-point", "list", "x"]).output


def test_a_folder_shows_when_its_names_change_and_after_a_restore(folder):  # noqa: F811
    _, overlay, _, _ = folder
    root = overlay.getattr(ROOT).mtime
    assert root == overlay.snapshot.timestamp  # untouched: the version's time
    put(overlay, "a.bin", b"x")
    made = overlay.getattr(ROOT).mtime
    assert made > root
    point = overlay.save_point("one")
    time.sleep(0.02)
    overlay.unlink(ROOT, "a.bin")
    gone = overlay.getattr(ROOT).mtime
    assert gone > made
    time.sleep(0.02)
    overlay.restore_point(point["id"], overlay.snapshot)
    assert overlay.lookup(ROOT, "a.bin") and overlay.getattr(ROOT).mtime > gone

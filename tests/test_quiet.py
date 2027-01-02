"""Quiet mode: the setting, what triggers it, and that the background helper keeps out of the way."""
from __future__ import annotations

import json
import sys
import time

import pytest
from click.testing import CliRunner

from av_engine import quiet
from av_cli.main import cli


@pytest.fixture(autouse=True)
def real(monkeypatch, tmp_path):
    monkeypatch.setattr("av_engine.fsutil.USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.delenv("AV_QUIET", raising=False)
    monkeypatch.setattr(quiet, "_last", 0)
    monkeypatch.setattr(quiet, "_full_screen", lambda: False)
    monkeypatch.setattr(quiet, "on_battery", lambda: False)
    monkeypatch.setattr("av_engine.sysres.available_mb", lambda: 8000.0)


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", "quiet", *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_on_off_auto_and_a_time_limit():
    assert av("status")["data"] == {"mode": "auto", "until": 0, "programs": [], "active": False, "reasons": []}
    assert av("on")["data"]["active"] is True
    assert av("off")["data"] == {**av("status")["data"], "mode": "off", "active": False}
    timed = av("on", "--for", "2h")["data"]
    assert timed["active"] and 7100 < timed["until"] - time.time() <= 7200
    later = quiet.status(timed["until"] + 1)
    assert later["mode"] == "auto" and not later["active"] and later["until"] == 0
    for bad in ("2", "h", "0m", "2x"):
        assert av("on", "--for", bad, code=15)["ok"] is False


def test_auto_reacts_to_each_trigger_and_holds(monkeypatch):
    now = 1_000_000
    for name, value in (("_full_screen", True), ("on_battery", True)):
        monkeypatch.setattr(quiet, name, lambda value=value: value)
        assert quiet.status(now)["active"]
        monkeypatch.setattr(quiet, name, lambda: False)
        assert quiet.status(now + 59)["active"] and not quiet.status(now + 61)["active"]
        now += 1000
    monkeypatch.setattr("av_engine.sysres.available_mb", lambda: 100.0)
    assert quiet.status(now)["reasons"] == ["little free memory"]


def test_the_users_program_list(monkeypatch):
    monkeypatch.setattr(quiet, "running_programs", lambda: {"game.exe"})
    assert av("auto", "--add", "Game.exe", "--add", "game.exe", "--add", "other")["data"]["programs"] == ["Game.exe", "other"]
    assert av("status")["data"]["reasons"] == ["a program from your list"]
    assert av("auto", "--remove", "GAME.EXE")["data"] == {"mode": "auto", "until": 0, "programs": ["other"], "active": True, "reasons": []}  # still held
    text = CliRunner().invoke(cli, ["quiet", "status"]).output
    assert "Quiet mode: active" in text and "other" in text


def test_a_damaged_file_means_the_default():
    quiet.path().parent.mkdir(parents=True, exist_ok=True)
    for content in (b"{", b"[1]", b'{"mode": "loud", "until": "x"}'):
        quiet.path().write_bytes(content)
        assert quiet.load() == {"mode": "auto", "until": 0, "programs": []}


def test_the_environment_override(monkeypatch):
    monkeypatch.setenv("AV_QUIET", "on")
    assert quiet.status()["reasons"] == ["AV_QUIET"] and quiet.active()
    monkeypatch.setenv("AV_QUIET", "off")
    av("on")
    assert not quiet.active()


def test_programs_and_battery_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    (tmp_path / "12").mkdir()
    (tmp_path / "12" / "comm").write_text("Game\n")
    (tmp_path / "13").mkdir()  # ended meanwhile: no comm
    (tmp_path / "13" / "comm").mkdir()
    assert quiet.running_programs(tmp_path) == {"game"}
    supplies = tmp_path / "power"
    for name, kind, online in (("AC", "Mains", "0"), ("BAT0", "Battery", "1")):
        (supplies / name).mkdir(parents=True)
        (supplies / name / "type").write_text(kind)
        (supplies / name / "online").write_text(online)
    (supplies / "odd").mkdir()
    monkeypatch.undo()
    monkeypatch.setattr(sys, "platform", "linux")
    assert quiet.on_battery(supplies)
    (supplies / "AC" / "online").write_text("1")
    assert not quiet.on_battery(supplies) and not quiet.on_battery(tmp_path / "none")


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows calls")
def test_the_windows_calls(monkeypatch):
    monkeypatch.undo()
    assert quiet._full_screen() in (True, False) and quiet.on_battery() in (True, False)
    assert "explorer.exe" in quiet.running_programs() or quiet.running_programs()


def test_no_background_process_while_quiet(tmp_path, monkeypatch):
    from av_engine import daemon_client
    from av_cli import daemon

    spawned: list = []
    monkeypatch.setattr(daemon_client, "spawn_detached", spawned.append)
    repo = tmp_path / "repo"
    (repo / ".av").mkdir(parents=True)
    monkeypatch.setenv("AV_QUIET", "on")
    assert daemon_client.maybe_auto_spawn(repo, "1.0.0") is False and not spawned
    server = daemon.DaemonServer(repo, "1.0.0")
    assert not server.should_stop()  # looked up every ten seconds only
    server._quiet_looked -= 11
    with server._exec_lock:
        assert not server.should_stop()  # never in the middle of a command
    assert server.should_stop()
    monkeypatch.setenv("AV_QUIET", "off")
    assert daemon_client.maybe_auto_spawn(repo, "1.0.0") is True and len(spawned) == 1

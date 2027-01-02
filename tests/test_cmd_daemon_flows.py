"""av daemon start/stop/status/restart with the daemon process itself faked: every branch of the command layer."""
import json
import sys

import pytest
from click.testing import CliRunner

from python.av_engine import daemon_common
from python.av_engine import daemon_client
from python.av_areas.system.command import daemon as cmd_daemon
from python.av_areas.system.service import daemon as daemon_service
from python.av_cli import daemon as daemon_module
from python.av_cli.main import cli

STATUS = {"pid": 4242, "cli_version": "9.9", "protocol": 1, "repo_root": "/r", "endpoint": "ep",
          "uptime_s": 12, "requests_served": 3, "rss_mb": 40.5, "peak_rss_mb": 50.1, "trimmed": 2}


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def fake(repo, monkeypatch):
    state = {"status": None, "spawned": [], "became_ready": True, "killed": [], "ran": []}
    monkeypatch.delenv("AV_NO_DAEMON", raising=False)
    monkeypatch.setattr(cmd_daemon, "_cli_version", lambda: "9.9")
    monkeypatch.setattr(daemon_client, "read_status", lambda root, ver: state["status"])

    def spawn(args):
        state["spawned"].append(args)
        if state["became_ready"]:
            state["status"] = dict(STATUS)

    monkeypatch.setattr(daemon_client, "spawn_detached", spawn)
    monkeypatch.setattr(daemon_module, "run", lambda root, ver, **kw: state["ran"].append(kw))
    monkeypatch.setattr(daemon_service.subprocess, "run", lambda cmd, **kw: state["killed"].append(cmd))
    monkeypatch.setattr(daemon_service.os, "kill", lambda pid, sig: state["killed"].append((pid, sig)), raising=False)
    return state, repo


def lock_path(repo):
    return daemon_common.lock_file(repo, daemon_module.PROTOCOL_VERSION, "9.9")


def test_status_text_and_json(fake):
    state, repo = fake
    assert "No daemon running" in av("daemon", "status").output
    assert json.loads(av("--output", "json", "daemon", "status").output)["data"]["running"] is False
    state["status"] = dict(STATUS)
    shown = av("daemon", "status").output
    for text in ("pid          : 4242", "uptime_s     : 12", "requests     : 3", "rss_mb       : 40.5", "peak_rss_mb  : 50.1", "trimmed      : 2"):
        assert text in shown
    state["status"] = {"pid": 1}
    assert "uptime_s" not in av("daemon", "status").output
    assert json.loads(av("--output", "json", "daemon", "status").output)["data"]["running"] is True


def test_start_spawns_and_reports(fake):
    state, repo = fake
    started = av("daemon", "start", "--idle-timeout", "30")
    assert "Daemon started (pid 4242)" in started.output
    assert state["spawned"][0][-1] == "30.0" and state["spawned"][0][0] == sys.executable
    assert "Daemon already running (pid 4242)" in av("daemon", "start").output
    as_json = json.loads(av("--output", "json", "daemon", "start").output)["data"]
    assert as_json["already_running"] is True


def test_start_json_and_slow_daemon(fake, monkeypatch):
    state, repo = fake
    assert json.loads(av("--output", "json", "daemon", "start").output)["data"]["started"] is True
    state["status"] = None
    state["became_ready"] = False
    clock = iter(range(0, 1000))
    import time as time_mod

    monkeypatch.setattr(time_mod, "monotonic", lambda: next(clock) / 2)
    monkeypatch.setattr(time_mod, "sleep", lambda s: None)
    lock_path(repo).unlink(missing_ok=True)
    slow = av("daemon", "start")
    assert "hasn't reported ready yet" in slow.output
    lock_path(repo).unlink(missing_ok=True)
    assert json.loads(av("--output", "json", "daemon", "start").output)["data"]["started"] is False


def test_start_handles_existing_and_stale_locks(fake):
    state, repo = fake
    lock = lock_path(repo)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("1")
    seen = iter([None, dict(STATUS)])
    import python.av_engine.daemon_client as dc

    original = dc.read_status
    dc.read_status = lambda root, ver: next(seen)
    try:
        racing = av("daemon", "start")
        assert "already running" in racing.output and not state["spawned"]
        lock.write_text("1")
        seen = iter([None, dict(STATUS)])
        dc.read_status = lambda root, ver: next(seen)
        as_json = json.loads(av("--output", "json", "daemon", "start").output)["data"]
        assert as_json["already_running"] is True
        lock.write_text("1")
        seen = iter([None, None, dict(STATUS)])
        dc.read_status = lambda root, ver: next(seen)
        stale = av("daemon", "start")
        assert "Daemon started" in stale.output and len(state["spawned"]) == 1
    finally:
        dc.read_status = original


def test_start_foreground(fake):
    state, repo = fake
    out = av("daemon", "start", "--foreground", "--idle-timeout", "5")
    assert "Running daemon in the foreground" in out.output and state["ran"] == [{"idle_timeout": 5.0}]
    quiet = av("--output", "json", "daemon", "start", "--foreground")
    assert "foreground" not in quiet.output and state["ran"][-1] == {}


def test_stop_variants(fake):
    state, repo = fake
    assert "No daemon running" in av("daemon", "stop").output
    assert json.loads(av("--output", "json", "daemon", "stop").output)["data"] == {"action": "stop", "was_running": False}
    state["status"] = dict(STATUS)
    state_path = daemon_common.state_file(repo, daemon_module.PROTOCOL_VERSION, "9.9")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{}")
    state_path.with_suffix(".key").write_text("k")
    done = av("daemon", "stop")
    assert "Daemon stopped." in done.output and not state_path.exists() and not state_path.with_suffix(".key").exists()
    assert state["killed"], "taskkill/kill was invoked"
    state["status"] = dict(STATUS)
    assert json.loads(av("--output", "json", "daemon", "stop").output)["data"]["stopped"] is True


def test_stop_when_the_process_is_already_gone(fake, monkeypatch):
    state, repo = fake
    state["status"] = dict(STATUS)

    def boom(*a, **k):
        raise OSError("gone")

    monkeypatch.setattr(daemon_service.subprocess, "run", boom)
    monkeypatch.setattr(daemon_service.os, "kill", boom, raising=False)
    gone = av("daemon", "stop")
    assert "state file removed" in gone.output
    state["status"] = {"cli_version": "9.9"}
    assert json.loads(av("--output", "json", "daemon", "stop").output)["data"]["stopped"] is False


def test_restart_stops_then_starts(fake, monkeypatch):
    state, repo = fake
    state["status"] = dict(STATUS)

    def after_stop(*a, **k):
        state["killed"].append("stop")
        state["status"] = None

    monkeypatch.setattr(daemon_service.subprocess, "run", after_stop)
    monkeypatch.setattr(daemon_service.os, "kill", after_stop, raising=False)
    out = av("daemon", "restart")
    assert out.exit_code == 0 and "Daemon started" in out.output

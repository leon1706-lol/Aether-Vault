"""`av driver ...` through the real click group: exit codes, JSON envelopes, and the Lite-only case."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_cli import driver_frame
from av_areas.system.command.driver import base as driver_base


def run(*args, json_mode=False, input=None):
    argv = (["--output", "json"] if json_mode else []) + ["driver", *args]
    return CliRunner().invoke(cli, argv, input=input)


def data(result):
    return json.loads(result.output)["data"]


def test_without_the_package_status_says_so_and_everything_else_exits_28(monkeypatch):
    monkeypatch.setattr(driver_frame, "driver_installed", lambda: False)
    result = run("status", json_mode=True)
    assert result.exit_code == 0 and data(result)["installed"] is False and "pip install" in data(result)["install"]
    assert "not installed" in run("status").output
    for command in (["enable"], ["modules"], ["off"], ["doctor"], ["configure"]):
        out = run(*command, json_mode=True)
        assert out.exit_code == 28, command
        assert json.loads(out.output)["error"]["code"] == "driver_required" and "pip install" in json.loads(out.output)["error"]["message"]


def test_the_full_cycle_through_the_cli():
    assert data(run("status", json_mode=True))["state"] == "installed, inactive"
    assert "inactive" in run("install").output or "installed" in run("install").output
    assert data(run("enable", "fs", json_mode=True))["modules"][-1] == "fs"
    listing = run("modules")
    assert "on " in listing.output and "(required)" in listing.output
    assert data(run("modules", json_mode=True))["modules"][0]["name"] == "core"
    assert run("disable", "fs").exit_code == 0
    assert "switched off" in run("off").output.lower() or "off" in run("off").output
    assert "switched off" in run("status").output and "av driver on" in run("status").output
    assert data(run("off", json_mode=True))["off"] is True
    assert run("on").exit_code == 0 and data(run("status", json_mode=True))["may_start"] is True
    assert run("disable").exit_code == 0 and "Installed but not enabled" in run("status").output
    assert "ok" in run("doctor").output and data(run("doctor", json_mode=True))["checks"]
    out = run("uninstall", "--purge-cache", "--yes")
    assert out.exit_code == 0 and "cache is deleted" in out.output


def test_uninstall_asks_first_and_can_be_aborted():
    run("enable")
    assert run("uninstall", input="n\n").exit_code == 1
    assert data(run("status", json_mode=True))["phase"] == "active"
    assert run("uninstall", input="y\n").exit_code == 0
    assert run("uninstall", "--yes", json_mode=True).exit_code == 0


def test_errors_use_the_published_exit_codes():
    run("enable")
    assert run("disable", "io", json_mode=True).exit_code == 15
    assert run("enable", "ghost", json_mode=True).exit_code == 15
    assert run("configure", "--set", "workers", json_mode=True).exit_code == 15
    assert run("configure", "--set", "workers=0", json_mode=True).exit_code == 15


def test_configure_shows_sets_and_confirms_the_weaker_verification():
    run("enable")
    shown = run("configure")
    assert shown.exit_code == 0 and "workers = 8" in shown.output
    assert run("configure", "--profile", "minimal").exit_code == 0 and "Profile: minimal" in run("configure").output
    assert run("configure", "--set", "disk_cache_gb=7", "--set", "cache.hot_copies=true").exit_code == 0
    assert run("configure", "--set", "verify.limit=tuned", json_mode=True).exit_code == 15
    assert run("configure", "--set", "verify.limit=tuned", input="n\n").exit_code == 15
    assert run("configure", "--set", "verify.limit=tuned", input="y\n").exit_code == 0
    assert data(run("configure", "--set", "verify.limit=session", "--yes", json_mode=True))["settings"]["verify.limit"] == "session"


def test_the_login_start_flags_set_and_unset_it(monkeypatch):
    from av_driver.core import autostart

    calls = []
    monkeypatch.setattr(autostart, "enable", lambda *a, **k: calls.append("on"))
    monkeypatch.setattr(autostart, "remove", lambda *a, **k: calls.append("off"))
    run("enable")
    assert data(run("configure", "--start-at-login", json_mode=True))["settings"]["start_at_login"] is True
    assert data(run("configure", "--no-start-at-login", json_mode=True))["settings"]["start_at_login"] is False
    assert calls == ["on", "off"]


def test_a_newer_state_file_exits_25(driver_home):
    driver_home.mkdir(parents=True)
    (driver_home / "state.json").write_text('{"version": 9}')
    out = run("enable", json_mode=True)
    assert out.exit_code == 25 and json.loads(out.output)["error"]["code"] == "format_unsupported"


class _Done:
    def __init__(self, code):
        self.returncode = code


def test_install_without_the_package_runs_pip_and_reports_a_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(driver_frame, "driver_installed", lambda: False)
    monkeypatch.setattr(driver_base.subprocess, "run", lambda command, check: calls.append(command) or _Done(1))
    out = run("install", json_mode=True)
    assert out.exit_code == 28 and calls[0][1:4] == ["-m", "pip", "install"] and "aether-vault-driver" in calls[0][-1]


def test_install_with_the_package_marks_it_installed_and_can_explain_the_filesystem_driver(monkeypatch):
    out = run("install", "--filesystem", json_mode=True)
    assert out.exit_code == 0 and data(out)["phase"] == "inactive" and "filesystem_help" in data(out)


@pytest.mark.parametrize("platform,needle", [("linux", "apt"), ("darwin", "macfuse")])
def test_filesystem_help_elsewhere_prints_the_command_instead_of_running_it(monkeypatch, platform, needle):
    monkeypatch.setattr(driver_base.sys, "platform", platform)
    monkeypatch.setattr(driver_base.subprocess, "run", lambda *a, **k: pytest.fail("must not run anything"))
    assert needle in driver_base._filesystem_help(True)


def test_filesystem_help_on_windows_asks_then_runs_winget(monkeypatch):
    monkeypatch.setattr(driver_base.sys, "platform", "win32")
    monkeypatch.setattr("av_driver.core.autostart.is_enabled", lambda: False)  # reads the registry
    ran = []
    monkeypatch.setattr(driver_base.subprocess, "run", lambda command, check: ran.append(command) or _Done(0))
    out = run("install", "--filesystem", input="n\n")
    assert "Not installed. Run it yourself" in out.output and ran == []
    assert "Installed." in run("install", "--filesystem", input="y\n").output and len(ran) == 1
    ran.clear()
    out = run("install", "--filesystem", "--yes")
    assert ran == [["winget", "install", "dokan-dev.Dokany"]] and "Installed." in out.output
    monkeypatch.setattr(driver_base.subprocess, "run", lambda command, check: _Done(5))
    assert "stopped (exit 5)" in run("install", "--filesystem", "--yes").output


def test_install_runs_pip_in_text_mode_and_goes_on_when_it_works(monkeypatch):
    state = {"present": False}
    monkeypatch.setattr(driver_frame, "driver_installed", lambda: state["present"])
    monkeypatch.setattr(driver_frame, "require_driver", lambda: __import__("av_driver.api", fromlist=["api"]))

    def fake_pip(command, check):
        state["present"] = True
        return _Done(0)

    monkeypatch.setattr(driver_base.subprocess, "run", fake_pip)
    out = run("install")
    assert out.exit_code == 0 and "Installing aether-vault-driver" in out.output and state["present"]


def test_the_windows_filesystem_step_in_json_mode_only_explains(monkeypatch):
    monkeypatch.setattr(driver_base.sys, "platform", "win32")
    monkeypatch.setattr("av_driver.core.autostart.is_enabled", lambda: False)  # reads the registry
    monkeypatch.setattr(driver_base.subprocess, "run", lambda *a, **k: pytest.fail("must not run anything"))
    out = run("install", "--filesystem", "--yes", json_mode=True)
    assert out.exit_code == 0 and "Run this yourself: winget install dokan-dev.Dokany" in data(out)["filesystem_help"]


def test_start_stop_restart_and_logs_through_the_cli(monkeypatch):
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "30")
    run("enable")
    started = run("start", json_mode=True)
    assert started.exit_code == 0 and data(started)["running"] is True
    assert "pid" in run("start").output and "running" in run("status").output
    assert run("restart", json_mode=True).exit_code == 0
    assert "restarted" in run("restart").output
    assert data(run("stop", json_mode=True))["was_running"] is True
    assert "was not running" in run("stop").output
    assert "stopped" in (run("start").output and run("stop").output)
    assert run("logs").exit_code == 0 and data(run("logs", "--lines", "5", json_mode=True))["lines"] is not None
    run("off")
    refused = run("start", json_mode=True)
    assert refused.exit_code == 28 and json.loads(refused.output)["error"]["code"] == "driver_required"


def test_doctor_gives_advice_only_for_what_failed(monkeypatch):
    checks = [{"class": "cache", "name": "space", "ok": True, "detail": "fine", "fix": "free some space", "blocking": False},
              {"class": "cache", "name": "index", "ok": False, "detail": "damaged", "fix": "av driver doctor --fix", "blocking": True}]
    report = {"classes": ["cache"], "checks": checks, "fixed": [], "ok": False}
    monkeypatch.setattr("av_driver.api.doctor", lambda context, fix=False: report)
    out = run("doctor").output
    assert "av driver doctor --fix" in out and "free some space" not in out

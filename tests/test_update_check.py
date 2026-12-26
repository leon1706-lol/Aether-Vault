import json
import os
import time

import pytest

from python.av_cli import update_check

_REAL_INSTALLED_VERSION = update_check._installed_version


@pytest.fixture(autouse=True)
def _isolate_user_config(tmp_path, monkeypatch):
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path / ".aether-vault")
    monkeypatch.setattr(update_check, "USER_CONFIG_PATH", tmp_path / ".aether-vault" / "config.json")
    monkeypatch.setattr(update_check, "_editable_install", lambda: False)  # the suite itself runs from a checkout
    monkeypatch.setattr(update_check, "_installed_version", lambda name: None)  # no AV Driver unless a test says so


def test_cache_hit_skips_network_call(monkeypatch):
    calls = []
    monkeypatch.setattr(update_check, "_fetch_latest_version", lambda *a, **k: calls.append(1) or "9.9.9")

    cfg = update_check.load_user_config()
    cfg["last_check_ts"] = time.time()
    cfg["last_check_result"] = {"checked_version": "1.0.0", "latest_version": "1.2.0"}
    update_check.save_user_config(cfg)

    result = update_check.check_for_update(cache_hours=12)
    assert result is not None
    assert result.latest == "1.2.0"
    assert result.is_outdated is True
    assert calls == []  # cache hit: no network call made


def test_network_failure_does_not_raise_and_does_not_poison_cache(monkeypatch):
    monkeypatch.setattr(update_check, "_fetch_latest_version", lambda *a, **k: None)
    result = update_check.check_for_update(force=True)
    assert result is None

    cfg = update_check.load_user_config()
    assert cfg["last_check_result"] is None  # cache untouched on failure


def test_version_comparison_outdated():
    assert update_check._is_outdated("1.0.0", "1.2.0") is True
    assert update_check._is_outdated("1.2.0", "1.2.0") is False
    assert update_check._is_outdated("1.10.0", "1.2.0") is False  # real semver compare


def test_update_check_disabled_skips_network(monkeypatch):
    calls = []
    monkeypatch.setattr(update_check, "_fetch_latest_version", lambda *a, **k: calls.append(1) or "9.9.9")
    cfg = update_check.load_user_config()
    cfg["update_check_enabled"] = False
    update_check.save_user_config(cfg)

    result = update_check.check_for_update()
    assert result is None
    assert calls == []


def test_av_no_update_check_env_skips_network_even_when_cache_is_stale(monkeypatch):
    monkeypatch.setenv("AV_NO_UPDATE_CHECK", "1")
    calls = []
    monkeypatch.setattr(update_check, "_fetch_latest_version", lambda *a, **k: calls.append(1) or "9.9.9")
    assert update_check.check_for_update() is None
    assert calls == []


def test_av_no_update_check_env_does_not_override_an_explicit_force(monkeypatch):
    # force=True is an explicit `av update` invocation -- the env var only suppresses the
    # implicit, routine-command checks (init's own check, the finally-block auto-update).
    monkeypatch.setenv("AV_NO_UPDATE_CHECK", "1")
    calls = []
    monkeypatch.setattr(update_check, "_fetch_latest_version", lambda *a, **k: calls.append(1) or "9.9.9")
    update_check.check_for_update(force=True)
    assert calls == [1]


def test_av_no_update_check_env_short_circuits_maybe_auto_update(monkeypatch):
    monkeypatch.setenv("AV_NO_UPDATE_CHECK", "1")
    _set_auto_update(True)
    calls = []
    monkeypatch.setattr(update_check, "check_for_update", lambda *a, **k: calls.append(1))
    assert update_check.maybe_auto_update() is False
    assert calls == []


def test_list_versions_sorted_descending(monkeypatch):
    # V1.5.0: `requests` is imported lazily inside list_versions()/_fetch_latest_version()
    # now (was a module-level `update_check.requests` attribute) so importing update_check
    # itself never pays requests' import cost -- patch the real `requests` module directly.
    import requests

    class _FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"releases": {"1.0.0": [{}], "1.2.0": [{}], "0.9.0": [{}], "1.1.0": []}}

    monkeypatch.setattr(requests, "get", lambda *a, **k: _FakeResp())
    versions = update_check.list_versions()
    assert versions == ["1.2.0", "1.0.0", "0.9.0"]  # 1.1.0 excluded: empty file list (yanked)


# ---------------------------------------------------------------------------
# maybe_auto_update — opt-in silent upgrade, wired into main.run() at process exit
# ---------------------------------------------------------------------------

def _set_auto_update(enabled: bool) -> None:
    cfg = update_check.load_user_config()
    cfg["auto_update"] = enabled
    update_check.save_user_config(cfg)


def test_maybe_auto_update_noop_when_not_opted_in(monkeypatch):
    _set_auto_update(False)
    calls = []
    monkeypatch.setattr(update_check, "check_for_update", lambda *a, **k: calls.append(1))

    assert update_check.maybe_auto_update() is False
    assert calls == []  # never even checks for an update if not opted in


def test_maybe_auto_update_noop_when_already_up_to_date(monkeypatch):
    _set_auto_update(True)
    monkeypatch.setattr(
        update_check, "check_for_update",
        lambda *a, **k: update_check.UpdateCheckResult(current="1.0.0", latest="1.0.0", is_outdated=False),
    )

    def fake_run(*a, **k):
        raise AssertionError("should not invoke pip when already up to date")

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert update_check.maybe_auto_update() is False


def test_maybe_auto_update_upgrades_when_outdated(monkeypatch):
    _set_auto_update(True)
    monkeypatch.setattr(
        update_check, "check_for_update",
        lambda *a, **k: update_check.UpdateCheckResult(current="1.0.0", latest="2.0.0", is_outdated=True),
    )

    calls = []

    class _FakeCompletedProcess:
        returncode = 0

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeCompletedProcess()

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert update_check.maybe_auto_update() is True
    assert calls and calls[0][-3:] == ["install", "--upgrade", "aether-vault"]


def test_maybe_auto_update_reports_failure_on_nonzero_pip_exit(monkeypatch):
    _set_auto_update(True)
    monkeypatch.setattr(
        update_check, "check_for_update",
        lambda *a, **k: update_check.UpdateCheckResult(current="1.0.0", latest="2.0.0", is_outdated=True),
    )

    class _FakeCompletedProcess:
        returncode = 1

    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeCompletedProcess())

    assert update_check.maybe_auto_update() is False


# ---------------------------------------------------------------------------
# The background process that auto-update runs in
# ---------------------------------------------------------------------------

def test_background_update_starts_once_per_window_and_keeps_its_output_apart(monkeypatch, tmp_path):
    import subprocess

    monkeypatch.delenv("AV_NO_UPDATE_CHECK", raising=False)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)))
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path)

    _set_auto_update(False)
    assert update_check.start_background_update() is False
    _set_auto_update(True)
    assert update_check.start_background_update() is True
    assert update_check.start_background_update() is False  # one already ran in this window

    (argv, kwargs), = started
    assert argv[1:] == ["-m", "av_cli.update_check"]
    assert kwargs["cwd"] == tmp_path and kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"].name == str(tmp_path / update_check.AUTO_UPDATE_LOG)
    assert ("creationflags" in kwargs) != ("start_new_session" in kwargs)


@pytest.mark.parametrize("system", ["nt", "posix"])
def test_background_update_detaches_on_every_system(monkeypatch, tmp_path, system):
    import subprocess
    from types import SimpleNamespace

    monkeypatch.delenv("AV_NO_UPDATE_CHECK", raising=False)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: started.append(kw))
    monkeypatch.setattr(update_check, "os", SimpleNamespace(name=system, environ={}))
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path)
    cfg = update_check.load_user_config()
    cfg.update(auto_update=True, auto_update_ran_ts=0.0)
    monkeypatch.setattr(update_check, "load_user_config", lambda: cfg)
    monkeypatch.setattr(update_check, "save_user_config", lambda c: None)

    assert update_check.start_background_update() is True
    assert ("creationflags" in started[0]) is (system == "nt")


@pytest.mark.parametrize("latest,main,engines", [("2.0.0", True, ["2.0.0"]), ("2.0.0", False, []), (None, True, [])])
def test_the_background_process_updates_av_then_the_local_engine(monkeypatch, latest, main, engines):
    from python.av_cli import docker_runtime

    calls, asked = [], []
    monkeypatch.setattr(update_check, "maybe_auto_update", lambda: calls.append("av"))
    monkeypatch.setattr(update_check, "check_for_update", lambda *a, **k: latest and update_check.UpdateCheckResult(
        current="1.0.0", latest=latest, is_outdated=True))
    monkeypatch.setattr(update_check.editions, "main_installed", lambda: main)
    monkeypatch.setattr(docker_runtime, "update_running_engine", lambda v, folder: asked.append(v) or "done")

    assert update_check.run_auto_update() == 0
    assert calls == ["av"] and asked == engines


def test_running_the_module_is_the_background_process(monkeypatch):
    import runpy

    monkeypatch.setenv("AV_NO_UPDATE_CHECK", "1")
    with pytest.raises(SystemExit) as done:
        runpy.run_module("python.av_cli.update_check", run_name="__main__")
    assert done.value.code == 0



# ---------------------------------------------------------------------------
# Audit fixes (V1.14.0.19)
# ---------------------------------------------------------------------------

def test_commands_that_start_together_start_one_updater(monkeypatch, tmp_path):
    import subprocess
    import threading

    monkeypatch.delenv("AV_NO_UPDATE_CHECK", raising=False)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: started.append(argv))
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path)
    _set_auto_update(True)
    gate = threading.Barrier(8)

    def command():
        gate.wait()
        update_check.start_background_update()

    threads = [threading.Thread(target=command) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(started) == 1


def test_a_second_background_updater_stands_aside_while_one_runs(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path)
    calls = []
    monkeypatch.setattr(update_check, "maybe_auto_update", lambda: calls.append("av"))
    with update_check._single_flight("auto-update.lock") as first:
        assert first is True
        assert update_check.run_auto_update() == 0
    assert calls == [] and "already running" in capsys.readouterr().out
    monkeypatch.setattr(update_check, "check_for_update", lambda *a, **k: None)
    assert update_check.run_auto_update() == 0 and calls == ["av"]  # the lock was released with the first holder


def test_single_flight_waits_for_the_holder_up_to_the_given_time(monkeypatch, tmp_path):
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path)
    with update_check._single_flight("x.lock") as outer:
        assert outer is True
        with update_check._single_flight("x.lock", wait=0.1) as inner:
            assert inner is False


def test_a_half_written_settings_file_is_read_again_not_replaced_by_defaults(monkeypatch, tmp_path):
    import json

    path = update_check.USER_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"profile": "lap', encoding="utf-8")
    # the other writer finishes while the reader waits (no timer: a loaded machine would miss its window)
    finish = json.dumps({"profile": "laptop", "auto_update": True})
    monkeypatch.setattr(update_check.time, "sleep", lambda seconds: path.write_text(finish, encoding="utf-8"))
    cfg = update_check.load_user_config()
    assert cfg["profile"] == "laptop" and cfg["auto_update"] is True


def test_a_settings_file_that_stays_broken_gives_the_defaults(monkeypatch):
    path = update_check.USER_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{nope", encoding="utf-8")
    monkeypatch.setattr(update_check.time, "sleep", lambda s: None)
    assert update_check.load_user_config() == update_check._DEFAULT_USER_CONFIG


@pytest.mark.parametrize("raw,editable", [
    ('{"dir_info": {"editable": true}, "url": "file:///src"}', True),
    ('{"dir_info": {}, "url": "file:///src"}', False),
    ('{"url": "https://example.test/x.whl"}', False),
    ("not json", False),
    (None, False),
])
def test_only_an_editable_install_is_recognised_as_a_checkout(monkeypatch, raw, editable):
    from importlib import metadata

    class _Dist:
        def read_text(self, name):
            return raw

    monkeypatch.undo()  # this test needs the real function, the fixture replaced it
    monkeypatch.setattr(metadata, "distribution", lambda name: _Dist())
    assert update_check._editable_install() is editable


def test_a_missing_package_is_not_an_editable_install(monkeypatch):
    from importlib import metadata

    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.undo()
    monkeypatch.setattr(metadata, "distribution", missing)
    assert update_check._editable_install() is False


def test_auto_update_leaves_a_source_checkout_alone(monkeypatch, capsys):
    _set_auto_update(True)
    monkeypatch.setattr(update_check, "_editable_install", lambda: True)
    monkeypatch.setattr(update_check, "check_for_update", lambda *a, **k: pytest.fail("no network for a checkout"))
    assert update_check.maybe_auto_update() is False
    assert "editable install" in capsys.readouterr().out


def test_a_pip_that_never_ends_is_stopped(monkeypatch):
    import subprocess

    _set_auto_update(True)
    monkeypatch.setattr(
        update_check, "check_for_update",
        lambda *a, **k: update_check.UpdateCheckResult(current="1.0.0", latest="2.0.0", is_outdated=True),
    )
    seen = {}

    def hang(cmd, **kwargs):
        seen.update(kwargs)
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", hang)
    assert update_check.maybe_auto_update() is False
    assert seen["timeout"] == update_check.PIP_TIMEOUT_SECONDS


def test_a_settings_path_that_cannot_be_read_gives_the_defaults(tmp_path):
    update_check.USER_CONFIG_PATH.mkdir(parents=True)  # exists, but opening it fails
    assert update_check.load_user_config() == update_check._DEFAULT_USER_CONFIG


def test_a_background_update_does_not_start_while_another_command_holds_the_claim(monkeypatch):
    import contextlib

    monkeypatch.setattr(update_check, "load_user_config", lambda: {"auto_update": True})
    monkeypatch.setattr(update_check, "_no_update_check_env", lambda: False)

    @contextlib.contextmanager
    def not_held(name, wait=0.0):
        yield False

    monkeypatch.setattr(update_check, "_single_flight", not_held)
    monkeypatch.setattr(update_check.subprocess, "Popen", lambda *a, **k: pytest.fail("must not start a second updater"))
    assert update_check.start_background_update() is False


def _outdated(monkeypatch):
    _set_auto_update(True)
    monkeypatch.setattr(
        update_check, "check_for_update",
        lambda *a, **k: update_check.UpdateCheckResult(current="1.0.0", latest="2.0.0", is_outdated=True),
    )


def _fake_pip(monkeypatch, codes, installed):
    """Records every subprocess call; the n-th pip call exits with codes[n]. `installed` maps package to version."""
    import subprocess

    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "pip" in cmd:
            pip_calls = [c for c in calls if "pip" in c]
            return type("P", (), {"returncode": codes[min(len(pip_calls) - 1, len(codes) - 1)]})()
        return type("P", (), {"returncode": 0})()

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(update_check, "_installed_version", lambda name: installed.get(name))
    return calls


def test_the_driver_is_named_explicitly_and_its_runtime_stopped_first(monkeypatch):
    _outdated(monkeypatch)
    calls = _fake_pip(monkeypatch, [0], {"aether-vault": "1.0.0", "aether-vault-driver": "1.0.0"})
    monkeypatch.setattr(update_check.editions, "main_installed", lambda: True)
    assert update_check.maybe_auto_update() is True
    assert calls[0][-2:] == ["driver", "stop"]
    assert calls[1][-4:] == ["install", "--upgrade", "aether-vault", "aether-vault-driver"]


def test_a_mount_record_whose_runtime_is_gone_does_not_block_updates(monkeypatch, tmp_path):
    import subprocess
    import sys

    from _isolated_env import subprocess_env

    ended = subprocess.Popen([sys.executable, "-c", ""], env=subprocess_env(tmp_path))
    ended.wait()
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    records = [{"path": "gone", "runtime": ended.pid}, {"path": "live", "runtime": os.getpid()}]
    (tmp_path / "mounts.json").write_text(json.dumps({"mounts": records}))
    assert update_check._driver_mounts() == 1


def test_nothing_is_upgraded_while_the_driver_has_a_mount(monkeypatch, tmp_path, capsys):
    _outdated(monkeypatch)
    calls = _fake_pip(monkeypatch, [0], {"aether-vault-driver": "1.0.0"})
    (tmp_path / "mounts.json").write_text('{"version": 1, "mounts": [{"path": "x"}]}')
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    assert update_check.maybe_auto_update() is False
    assert calls == [] and "mounted" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["not json", "[]", '{"mounts": "x"}', '{"mounts": []}'])
def test_a_missing_or_odd_mounts_file_means_nothing_is_mounted(monkeypatch, tmp_path, text):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path))
    assert update_check._driver_mounts() == 0
    (tmp_path / "mounts.json").write_text(text)
    assert update_check._driver_mounts() == 0


def test_the_default_driver_folder_is_read_when_the_variable_is_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("AV_DRIVER_HOME", raising=False)
    monkeypatch.setattr(update_check.Path, "home", lambda: tmp_path)
    folder = tmp_path / ".aether-vault" / "driver"
    folder.mkdir(parents=True)
    (folder / "mounts.json").write_text('{"mounts": [1, 2]}')
    assert update_check._driver_mounts() == 2


def test_a_failed_upgrade_puts_every_package_back_together(monkeypatch):
    import subprocess

    _outdated(monkeypatch)
    state = {"aether-vault-lite": "1.0.0", "aether-vault-driver": "1.0.0"}
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "pip" in cmd and "--upgrade" in cmd:
            state["aether-vault-lite"] = "2.0.0"  # the first package was upgraded, the second failed
            return type("P", (), {"returncode": 1})()
        if "pip" in cmd:
            state["aether-vault-lite"] = "1.0.0"
        return type("P", (), {"returncode": 0})()

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(update_check, "_installed_version", state.get)
    assert update_check.maybe_auto_update() is False
    pips = [c for c in calls if "pip" in c]
    assert len(pips) == 2 and pips[1][-1] == "aether-vault-lite==1.0.0" and state["aether-vault-lite"] == "1.0.0"


def test_a_failed_upgrade_that_changed_nothing_has_nothing_to_put_back(monkeypatch):
    _outdated(monkeypatch)
    calls = _fake_pip(monkeypatch, [1], {"aether-vault-lite": "1.0.0"})
    assert update_check.maybe_auto_update() is False
    assert len([c for c in calls if "pip" in c]) == 1


def test_a_stuck_runtime_stop_does_not_block_the_update(monkeypatch):
    import subprocess

    _outdated(monkeypatch)
    monkeypatch.setattr(update_check, "_installed_version", lambda name: "1.0.0" if name.endswith("driver") else None)

    def run(cmd, **kwargs):
        if "pip" in cmd:
            return type("P", (), {"returncode": 0})()
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(subprocess, "run", run)
    assert update_check.maybe_auto_update() is True


def test_the_installed_version_comes_from_the_package_metadata():
    assert _REAL_INSTALLED_VERSION("pytest") and _REAL_INSTALLED_VERSION("no-such-package-av") is None

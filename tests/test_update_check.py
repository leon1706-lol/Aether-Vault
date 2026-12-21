import time

import pytest

from python.av_cli import update_check


@pytest.fixture(autouse=True)
def _isolate_user_config(tmp_path, monkeypatch):
    monkeypatch.setattr(update_check, "USER_CONFIG_DIR", tmp_path / ".aether-vault")
    monkeypatch.setattr(update_check, "USER_CONFIG_PATH", tmp_path / ".aether-vault" / "config.json")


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


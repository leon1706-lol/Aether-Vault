"""State, configuration and modules of AV Driver: what is saved, what is refused, and that off means off."""
from __future__ import annotations

import json

import pytest

from av_driver import driver_version
from av_driver import api
from av_driver.core import config, modules, state
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError, errno_name, ntstatus_name


def test_the_driver_home_follows_the_environment_and_otherwise_the_user_folder(monkeypatch, tmp_path):
    assert driver_home() == tmp_path / "driver-home"
    monkeypatch.delenv("AV_DRIVER_HOME")
    assert driver_home().parts[-2:] == (".aether-vault", "driver")


def test_a_write_leaves_the_old_file_when_it_fails(tmp_path, monkeypatch):
    target = tmp_path / "x" / "f.json"
    atomic_write_json(target, {"a": 1})
    import os

    def boom(*args):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write_json(target, {"a": 2})
    assert json.loads(target.read_text()) == {"a": 1}
    assert [p.name for p in target.parent.iterdir()] == ["f.json"]


def test_a_failed_cleanup_does_not_hide_the_original_error(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("replace")))
    monkeypatch.setattr(os, "unlink", lambda *a: (_ for _ in ()).throw(OSError("unlink")))
    with pytest.raises(OSError, match="replace"):
        atomic_write_json(tmp_path / "f.json", {})


def test_a_newer_file_version_is_refused_and_a_damaged_file_gives_the_default(tmp_path):
    path = tmp_path / "f.json"
    assert read_versioned(path, 1, {"d": 1}) == {"d": 1}
    path.write_text("not json")
    assert read_versioned(path, 1, {"d": 1}) == {"d": 1}
    path.write_text("[1]")
    assert read_versioned(path, 1, {"d": 1}) == {"d": 1}
    path.write_text('{"version": 2}')
    with pytest.raises(DriverError) as caught:
        read_versioned(path, 1, {})
    assert caught.value.exit_code == 25 and caught.value.code == "format_unsupported"
    path.write_text('{"version": 1, "k": 2}')
    assert read_versioned(path, 1, {})["k"] == 2


def test_every_error_reason_maps_to_a_published_exit_code():
    assert DriverError("driver_required", "x").exit_code == 28
    assert DriverError("mountpoint_invalid", "x").exit_code == 29
    assert DriverError("integrity_failed", "x").exit_code == 26
    assert DriverError("branch_moved", "x").exit_code == 14
    assert (errno_name("read_only"), ntstatus_name("read_only")) == ("EROFS", "STATUS_MEDIA_WRITE_PROTECTED")
    assert errno_name("not_found") == "ENOENT" and ntstatus_name("mount_failed") is None


def test_defaults_profiles_and_overrides():
    cfg = config.load()
    assert cfg["profile"] == "balanced" and config.effective_limits(cfg)["workers"] == 8
    assert config.configure(profile="minimal")["limits"] == {} and config.effective_limits(config.load())["workers"] == 2
    cfg = config.configure(sets={"disk_cache_gb": "50", "io.use_for_cli": "true"})
    assert cfg["profile"] == "custom" and cfg["limits"]["disk_cache_gb"] == 50 and cfg["settings"]["io.use_for_cli"] is True
    assert config.effective_settings(cfg)["verify.limit"] == "session"
    assert config.configure(sets={"profile": "performance"})["profile"] == "performance"
    assert config.configure(profile="custom")["profile"] == "custom"


@pytest.mark.parametrize("sets", [{"workers": "0"}, {"workers": "x"}, {"memory_cache_mb": "-1"}, {"workers": "99999"}, {"nonsense": "1"},
                                  {"verify.limit": "never"}, {"cache.hot_copies": "maybe"}, {"profile": "huge"}])
def test_bad_values_are_refused_and_nothing_is_saved(sets):
    before = config.load()
    with pytest.raises(DriverError) as caught:
        config.configure(sets=sets)
    assert caught.value.exit_code == 15 and config.load() == before


def test_validate_refuses_unknown_keys_and_wrong_shapes():
    for bad in ({"settings": {"bogus": True}}, {"settings": {"io.use_for_cli": "yes"}}, {"version": 1, "extra": 1}, {"limits": []}, {"settings": []}, [], {"limits": {"workers": True}}, {"limits": {"bogus": 1}},
                {"profile": "huge"}):
        with pytest.raises(DriverError):
            config.validate(bad)  # type: ignore[arg-type]
    with pytest.raises(DriverError):
        config.configure(profile="huge")


def test_a_damaged_config_falls_back_to_the_defaults_and_a_newer_one_is_refused():
    config.config_path().parent.mkdir(parents=True)
    config.config_path().write_text('{"version": 1, "limits": {"workers": 0}}')
    assert config.load() == config.default_config()
    config.config_path().write_text('{"version": 9}')
    with pytest.raises(DriverError):
        config.load()


def test_modules_close_over_what_they_need_and_report_dependents():
    assert modules.closure(["container"]) == ["core", "io", "security", "fs", "container"]
    assert modules.closure(["accel"]) == ["core", "io", "data", "accel"]
    with pytest.raises(KeyError):
        modules.closure(["nope"])
    assert modules.dependents("fs", ["core", "fs", "container"]) == ["container"]
    assert modules.dependents("core", ["core"]) == []
    assert set(modules.DEFAULT_ENABLED) == {"core", "io", "security", "cache", "data"}


def test_the_lifecycle_in_the_state_file_follows_the_proven_rules():
    assert state.summary()["state"] == "installed, inactive" and not state.may_start()  # the package is here
    api.install()
    assert state.summary()["state"] == "installed, inactive" and not state.may_start()
    api.enable()
    assert state.may_start() and state.summary()["state"] == "active"
    api.enable(["fs"])
    assert "fs" in state.load()["modules"]
    api.switch_off()
    assert state.summary()["state"] == "switched off" and not state.may_start()
    assert state.load()["previous_modules"] == state.load()["modules"]
    api.switch_on()
    assert state.may_start()
    api.disable()
    assert state.load()["modules"] == [] and not state.may_start()
    api.uninstall()  # the settings go; the package stays, installed and inactive
    assert state.load()["phase"] == "inactive" and not state.state_path().exists()


def test_the_environment_switch_closes_the_gate_from_outside(monkeypatch):
    api.enable()
    assert state.may_start()
    monkeypatch.setenv("AV_DRIVER", "off")
    assert not state.may_start()


def test_module_changes_are_checked():
    api.enable(["fs"])
    for bad, text in ((["cache", "io"], "required"), (["ghost"], "unknown module"), (["fs", "io"], "required")):
        with pytest.raises(DriverError, match=text):
            api.disable(bad)
    api.enable(["container"])
    with pytest.raises(DriverError, match="needed by container"):
        api.disable(["fs"])
    api.disable(["container"])
    api.disable(["fs"])
    with pytest.raises(DriverError, match="unknown module"):
        api.enable(["ghost"])


def test_uninstall_removes_settings_and_keeps_or_purges_the_cache(driver_home):
    api.enable()
    config.configure(profile="minimal")
    (driver_home / "cache" / "objects").mkdir(parents=True)
    (driver_home / "mounts.json").write_text("{}")
    assert api.uninstall()["removed"] == ["config.json", "state.json", "mounts.json"] and (driver_home / "cache").is_dir()
    api.enable()
    assert "cache" in api.uninstall(purge_cache=True)["removed"] and not (driver_home / "cache").exists()


def test_status_modules_and_doctor_report_without_starting_anything(driver_home, monkeypatch):
    data = api.status()
    assert data["state"] == "installed, inactive" and data["limits"]["workers"] == 8 and data["version"] == driver_version()
    assert [m["enabled"] for m in api.modules()] == [False] * len(modules.MODULES)
    names = {c["name"]: c for c in api.doctor()["checks"]}
    assert names["installed"]["ok"]
    api.enable()
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": True})
    report = api.doctor()
    assert report["ok"] and all(c["ok"] for c in report["checks"])
    api.switch_off()
    assert not api.doctor()["ok"]


@pytest.mark.parametrize("platform,key", [("win32", "dokany"), ("darwin", "macfuse"), ("linux", "fuse3")])
def test_filesystem_driver_detection_per_platform(monkeypatch, platform, key):
    monkeypatch.setattr(api.sys, "platform", platform)
    assert key in api.filesystem_drivers()


def test_a_present_filesystem_driver_is_found(monkeypatch, tmp_path):
    (tmp_path / "System32").mkdir()
    (tmp_path / "System32" / "dokan2.dll").write_bytes(b"")
    monkeypatch.setattr(api.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert api.filesystem_drivers()["dokany"] is True


def test_api_configure_returns_the_new_status_and_doctor_names_a_newer_config(driver_home):
    assert api.configure(profile="performance")["limits"]["workers"] == 32
    assert api.configure(sets={"workers": "3"})["limits"]["workers"] == 3
    config.config_path().write_text('{"version": 9}')
    report = {c["name"]: c for c in api.doctor()["checks"]}
    assert not report["configuration"]["ok"] and "newer" in report["configuration"]["detail"]


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    calls = []
    from av_driver.core import autostart

    monkeypatch.setattr(autostart.subprocess, "run", lambda command, **kw: calls.append(command))
    return home, calls


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_start_at_login_writes_one_user_file_and_removes_it(fake_home, monkeypatch, platform):
    from av_driver.core import autostart

    home, calls = fake_home
    monkeypatch.setattr(autostart.sys, "platform", platform)
    assert autostart.is_enabled() is False and autostart.remove() is False
    assert api.configure(sets={"start_at_login": "true"})["login_entry"] is True
    path = autostart.agent_path() if platform == "darwin" else autostart.unit_path()
    text = path.read_text()
    assert "av_driver.core.runtime" in text and str(home) in str(path)
    assert ("RunAtLoad" in text) == (platform == "darwin")
    assert (any("enable" in c for c in calls)) == (platform != "darwin")
    assert api.configure(sets={"start_at_login": "false"})["login_entry"] is False and not path.exists()
    api.configure(sets={"start_at_login": "true"})
    api.uninstall()
    assert not path.exists() and api.status()["login_entry"] is False


def test_a_missing_systemctl_does_not_break_start_at_login(fake_home, monkeypatch):
    from av_driver.core import autostart

    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setattr(autostart.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("systemctl")))
    autostart.enable()
    assert autostart.is_enabled() is True
    assert autostart.remove() is True


def test_the_login_command_uses_the_windowless_python_on_windows(tmp_path, monkeypatch):
    from av_driver.core import autostart

    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(autostart.sys, "executable", str(python))
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    assert autostart.command()[0].endswith("pythonw.exe")
    (tmp_path / "pythonw.exe").unlink()
    assert autostart.command()[0].endswith("python.exe")


def test_status_and_doctor_name_the_core_that_runs(driver_home, monkeypatch):
    from av_areas.system.command.driver.group import _status_lines
    from av_driver.core import nativecore

    api.enable()
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": True})
    monkeypatch.setenv(nativecore.VARIABLE, "python")
    assert api.status()["core"] == {"running": "python", "why": "chosen"}
    assert "Core: python (chosen)" in _status_lines(api.status())
    assert {c["name"]: c for c in api.doctor()["checks"]}["compiled core"]["ok"]
    monkeypatch.setenv(nativecore.VARIABLE, "native")
    monkeypatch.setattr(nativecore, "built", lambda: None)
    report = api.doctor()
    missing = {c["name"]: c for c in report["checks"]}["compiled core"]
    assert not report["ok"] and not missing["ok"] and "core=auto" in missing["fix"]

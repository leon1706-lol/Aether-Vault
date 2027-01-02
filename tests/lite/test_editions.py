"""Edition detection, `av edition`, the confirmed install of AV Main, and `av capabilities`."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from python.av_engine import fsutil
from python.av_engine import editions
from python.av_areas.system.service import edition as cmd_edition


from .conftest import needs_main

@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv(editions.ENV_VAR, raising=False)


def installed(monkeypatch, value: bool):
    monkeypatch.setattr(editions, "main_installed", fake_probe(lambda: value))


def fake_probe(answer):
    answer.cache_clear = lambda: None
    return answer


def test_detection_follows_the_installed_packages(no_env, monkeypatch):
    for value, expected in ((True, "main"), (False, "lite")):
        installed(monkeypatch, value)
        info = editions.describe()
        assert (info["edition"], info["source"], info["note"]) == (expected, "installed packages", None)


def test_precedence_environment_then_setting(no_env, monkeypatch):
    installed(monkeypatch, True)
    cmd_edition.store_setting("lite")
    assert editions.describe()["source"] == "user config" and editions.is_lite()
    monkeypatch.setenv(editions.ENV_VAR, "main")
    assert editions.describe()["source"] == "environment" and not editions.is_lite()
    monkeypatch.setenv(editions.ENV_VAR, "auto")
    assert editions.current() == "main"
    monkeypatch.setenv(editions.ENV_VAR, "nonsense")
    assert editions.current() == "lite"


def test_main_selected_without_the_package(no_env, monkeypatch):
    installed(monkeypatch, False)
    cmd_edition.store_setting("main")
    info = editions.describe()
    assert info["edition"] == "lite" and "not installed" in info["note"]


@needs_main
def test_main_installed_probe(monkeypatch):
    editions.main_installed.cache_clear()
    assert editions.main_installed() is True  # the dev venv has both distributions
    editions.main_installed.cache_clear()
    monkeypatch.setitem(sys.modules, "av_main", None)
    assert editions.main_installed() is False


def test_setting_keeps_other_keys_and_auto_removes_it():
    path = fsutil.USER_CONFIG_DIR / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"profile": "lowmem"}), encoding="utf-8")
    cmd_edition.store_setting("lite")
    assert editions.user_setting() == "lite"
    cmd_edition.store_setting("auto")
    assert json.loads(path.read_text(encoding="utf-8")) == {"profile": "lowmem"} and editions.user_setting() is None
    path.write_text("not json", encoding="utf-8")
    assert editions.user_setting() is None
    cmd_edition.store_setting("lite")
    assert editions.user_setting() == "lite"


@needs_main
def test_edition_command_switches_both_ways(no_env, av):
    assert av.json("edition")["data"]["edition"] == "main"
    out = av("edition", "--set", "lite").output
    assert "Aether Vault Edition: Lite" in out and "Nothing was uninstalled" in out
    assert av.json("edition")["data"]["source"] == "user config"
    assert "Aether Vault Edition: Main" in av("edition", "--set", "main").output
    av("edition", "--set", "auto")
    assert av.json("edition")["data"]["source"] == "installed packages"


def test_edition_shows_note_and_low_memory_hint(no_env, monkeypatch, av):
    installed(monkeypatch, False)
    cmd_edition.store_setting("main")
    monkeypatch.setattr("python.av_engine.sysres.total_ram_mb", lambda: 4096.0)
    out = av("edition").output
    assert "not installed" in out and "lowmem" in out


def test_package_versions_of_missing_distribution(monkeypatch):
    from importlib import metadata

    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "version", missing)
    assert cmd_edition.package_versions() == {"aether-vault-lite": None, "aether-vault": None, "aether-vault-driver": None}
    assert cmd_edition.install_command()[-1] == "aether-vault"


class Pip:
    """Stands in for pip and the import probe that follows it."""

    def __init__(self, returncode=0, probe=0):
        self.calls, self.returncode, self.probe = [], returncode, probe

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        code = self.returncode if "pip" in args else self.probe
        return subprocess.CompletedProcess(args, code, "", "no matching distribution")


@pytest.fixture
def without_main(no_env, monkeypatch):
    state = {"installed": False}
    probe = lambda: state["installed"]
    probe.cache_clear = lambda: None
    monkeypatch.setattr(editions, "main_installed", probe)
    return state


def test_install_needs_yes_in_json_mode(without_main, monkeypatch, av):
    pip = Pip()
    monkeypatch.setattr(cmd_edition.subprocess, "run", pip)
    message = av.json("edition", "--set", "main", code=15)["error"]["message"]
    assert "--yes" in message and "pip install" in message and not pip.calls


def test_install_declined(without_main, monkeypatch, av):
    pip = Pip()
    monkeypatch.setattr(cmd_edition.subprocess, "run", pip)
    out = av("edition", "--set", "main", code=15, input="n\n")
    assert "This runs:" in out.output and not pip.calls and editions.user_setting() is None


def test_install_confirmed_uses_the_same_version(without_main, monkeypatch, av):
    pip = Pip()

    def run(args, **kwargs):
        if "pip" in args:
            without_main["installed"] = True
        return pip(args, **kwargs)

    monkeypatch.setattr(cmd_edition.subprocess, "run", run)
    av("edition", "--set", "main", input="y\n")
    assert pip.calls[0][1:4] == ["-m", "pip", "install"]
    assert pip.calls[0][4] == f"aether-vault=={cmd_edition.package_versions()['aether-vault-lite']}"
    assert editions.user_setting() == "main"


@pytest.mark.parametrize("returncode,probe", [(1, 0), (0, 1)])
def test_install_failure_stays_lite(without_main, monkeypatch, av, returncode, probe):
    monkeypatch.setattr(cmd_edition.subprocess, "run", Pip(returncode, probe))
    message = av.json("edition", "--set", "main", "--yes", code=15)["error"]["message"]
    assert "still AV Lite" in message and "no matching distribution" in message
    assert editions.user_setting() is None


@needs_main
def test_capabilities_in_lite(repo, av):
    data = av.json("capabilities")["data"]
    status = {row["name"]: row["status"] for row in data["software"]}
    assert status["Repository engine"] == "Available" and status["Registry server"].startswith("Installed, not active")
    assert data["repository"]["compatible"] and data["remote"] is None and data["account"] == {"signed_in": False}
    out = av("capabilities").output
    assert "Repository format: Compatible" in out and "none configured" in out and "not signed in" in out


def test_capabilities_outside_a_repository_without_main(tmp_path, monkeypatch, lite, av):
    monkeypatch.chdir(tmp_path)
    installed(monkeypatch, False)
    data = av.json("capabilities")["data"]
    assert data["repository"] is None
    assert {r["status"] for r in data["software"] if r["edition"] == "main"} == {"Not installed"}
    assert "Repository: none here" in av("capabilities").output


class Answer:
    def __init__(self, error=None):
        self.error = error

    def __call__(self, url, timeout):
        if self.error:
            raise self.error
        return self

    def raise_for_status(self):
        pass

    def json(self):
        return {"version": "9.9.9"}


def test_capabilities_remote_reachable_and_offline(repo, monkeypatch, av):
    import requests

    av("remote", "add", "origin", "http://127.0.0.1:9")
    monkeypatch.setattr(requests, "get", Answer())
    assert av.json("capabilities")["data"]["remote"] == {"url": "http://127.0.0.1:9", "status": "reachable", "version": "9.9.9"}
    monkeypatch.setattr(requests, "get", Answer(requests.ConnectionError()))
    assert av.json("capabilities")["data"]["remote"]["status"] == "unknown"
    assert "Remote server: http://127.0.0.1:9 (unknown)" in av("capabilities").output


def test_capabilities_signed_in(repo, monkeypatch, av):
    from python.av_engine import accounts_store

    monkeypatch.setattr(accounts_store, "load", lambda: {"active": "me", "accounts": {"me": {"kind": "server", "url": "https://x"}}})
    assert av.json("capabilities")["data"]["account"] == {"signed_in": True, "name": "me", "kind": "server", "url": "https://x"}
    assert "Account: me" in av("capabilities").output


def test_update_targets_the_installed_distribution(monkeypatch):
    from python.av_cli import update_check

    installed(monkeypatch, True)
    assert update_check.package_name() == "aether-vault"
    installed(monkeypatch, False)
    assert update_check.package_name() == "aether-vault-lite"
    assert update_check.pypi_json_url().endswith("/aether-vault-lite/json")

"""`av driver doctor`: the seven problem classes, each with its next step, and what --fix may clear."""
from __future__ import annotations

import os
import sys
import time

import pytest

from av_driver import driver_version
from av_driver import api
from av_driver.core import ipc, state
from tests.driver.core.test_cmd_driver import data, run


def by_name(report):
    return {c["name"]: c for c in report["checks"]}


def test_every_class_has_at_least_one_check_on_a_plain_machine():
    report = api.doctor()
    assert {c["class"] for c in report["checks"]} == set(report["classes"])
    names = by_name(report)
    assert names["repository"]["ok"] and names["remote"]["ok"] and names["driver folder"]["ok"] and names["free disk"]["ok"]
    assert names["installed"]["ok"] and report["ok"] is True
    state.uninstall()  # a written "not installed" is kept; only blocking problems count, and this is not one
    again = api.doctor()
    assert not by_name(again)["installed"]["ok"] and by_name(again)["installed"]["fix"] == "av driver install" and again["ok"]


def test_a_repository_problem_names_its_class_and_blocks():
    report = api.doctor({"repository": {"compatible": False, "problem": "needs a newer av"}})
    names = by_name(report)
    assert names["repository"]["class"] == "local repository" and "needs a newer av" in names["repository"]["detail"]
    assert names["repository format"]["class"] == "storage format" and not names["repository format"]["ok"]
    assert report["ok"] is False
    assert by_name(api.doctor({"repository": {"compatible": True}}))["repository format"]["ok"]


def test_the_remote_is_connectivity_never_a_blocking_error():
    down = by_name(api.doctor({"remote": {"status": "unknown", "url": "http://r"}}))["remote"]
    assert not down["ok"] and "offline" in down["fix"] and down["blocking"] is False
    old = by_name(api.doctor({"remote": {"status": "reachable", "url": "http://r", "driver": {}}}))
    assert not old["registry support"]["ok"] and old["registry support"]["class"] == "storage format"
    new = by_name(api.doctor({"remote": {"status": "reachable", "url": "http://r", "driver": {"range_reads": True}}}))
    assert new["registry support"]["ok"]
    assert "registry support" not in by_name(api.doctor({"remote": {"status": "reachable", "url": "http://r"}}))


@pytest.mark.parametrize("lite,fits", [("1.15.0", True), ("1.15.1.dev3+gabc", True), ("1.14.0", False), ("2.0.0", False), ("x.y", False)])
def test_the_lite_version_range(lite, fits):
    row = by_name(api.doctor({"lite_version": lite}))["AV Lite"]
    assert row["ok"] is fits and row["blocking"] is False
    assert "AV Lite" not in by_name(api.doctor({"lite_version": "dev"}))


def test_a_newer_runtime_than_the_installed_driver_asks_for_a_restart():
    api.enable()
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", os.getpid(), "0.9.0")
    row = by_name(api.doctor())["runtime"]
    assert not row["ok"] and row["fix"] == "av driver restart"
    ipc.write_endpoint("nowhere", os.getpid(), driver_version())
    assert by_name(api.doctor())["runtime"]["ok"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_a_readable_secret_is_reported():
    api.enable()
    secret = ipc.load_secret(create=True)
    path = ipc.run_dir() / "secret"
    assert secret and by_name(api.doctor())["runtime secret"]["ok"]
    os.chmod(path, 0o644)
    assert not by_name(api.doctor())["runtime secret"]["ok"]


def test_a_folder_that_cannot_be_written_is_a_permissions_problem(monkeypatch):
    real = type(api.driver_home()).write_bytes

    def refuse(self, data_):
        if self.name == ".probe":
            raise PermissionError("denied")
        return real(self, data_)

    monkeypatch.setattr(type(api.driver_home()), "write_bytes", refuse)
    row = by_name(api.doctor())["driver folder"]
    assert not row["ok"] and row["class"] == "permissions" and "denied" in row["detail"]


def test_cache_checks_report_disk_and_damaged_entries(driver_home):
    api.configure(sets={"min_free_gb": "1000000"})
    assert not by_name(api.doctor())["free disk"]["ok"]
    (driver_home / "cache" / "quarantine").mkdir(parents=True)
    (driver_home / "cache" / "quarantine" / "abc").write_bytes(b"x")
    row = by_name(api.doctor())["quarantine"]
    assert not row["ok"] and "1 damaged" in row["detail"] and "cache verify" in row["fix"]


def test_fix_clears_a_stale_endpoint_and_old_partial_downloads_only(driver_home):
    api.enable()
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", 2**22, driver_version())  # nobody lives there
    partial = driver_home / "cache" / "partial"
    partial.mkdir(parents=True)
    old, fresh = partial / "old", partial / "fresh"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    long_ago = time.time() - 7200
    os.utime(old, (long_ago, long_ago))
    assert api.doctor()["fixed"] == []
    report = api.doctor(fix=True)
    assert len(report["fixed"]) == 2 and ipc.read_endpoint() is None and not old.exists() and fresh.exists()
    assert api.doctor(fix=True)["fixed"] == []
    fresh.unlink()


def test_the_cli_groups_the_report_by_class_and_passes_the_repository_and_remote(monkeypatch, tmp_path):
    from av_areas.system.service import capabilities as cmd_capabilities
    from av_areas.system.command.driver import base as driver_base
    from av_areas.system.service import capabilities as capabilities_service

    run("enable")
    text = run("doctor").output
    for kind in api.CLASSES:
        assert f"{kind}:" in text
    monkeypatch.setattr(driver_base, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(cmd_capabilities, "repository_layer", lambda root: {"compatible": True, "problem": None})
    monkeypatch.setattr(cmd_capabilities, "remote_layer", lambda root: {"status": "reachable", "url": "http://x", "version": "1"})
    monkeypatch.setattr(capabilities_service, "remote_driver_block", lambda url: {"range_reads": True})
    report = data(run("doctor", "--fix", json_mode=True))
    assert by_name(report)["registry support"]["ok"] and by_name(report)["repository"]["ok"]
    assert "fixed" in report


def test_what_a_module_says_is_wrong_shows_without_blocking(monkeypatch):
    from av_driver.core import modules as catalogue
    from av_driver.core import state

    state.enable(["fabric"])
    monkeypatch.setattr(type(catalogue.MODULES["fabric"]), "health",
                        lambda self: ["first thing", "second thing"] if self.name == "fabric" else [])
    found = [c for c in api.doctor()["checks"] if c["name"].startswith("module fabric")]
    assert [(c["name"], c["detail"], c["ok"], c["blocking"]) for c in found] == [
        ("module fabric", "first thing", False, False), ("module fabric 2", "second thing", False, False)]

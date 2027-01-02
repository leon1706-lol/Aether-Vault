"""`av driver capabilities`: the matrix, its layers, and the published schemas."""
from __future__ import annotations

import json

import jsonschema
import pytest

from av_cli import core
from av_driver import api
from tests.driver.core.test_cmd_driver import data, run
from av_areas.system.command.driver import base as driver_base
from av_areas.system.service import capabilities as capabilities_service

NONE, FALLBACK, FULL = 0, 1, 2


def row(report, name):
    return next(r for r in report["capabilities"] if r["name"] == name)


def test_nothing_enabled_means_nothing_available_but_a_local_read_path():
    report = api.capabilities()
    assert report["driver"]["state"] == "installed, inactive"
    assert row(report, "mount")["effective"] == NONE and row(report, "verified cache")["effective"] == NONE
    assert row(report, "gpu loading")["effective"] == NONE


def test_the_effective_level_is_the_lowest_layer(monkeypatch):
    api.enable(["fs"])
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": True})
    assert row(api.capabilities(), "mount")["effective"] == FULL
    assert row(api.capabilities("lite", repository_ok=False), "mount")["effective"] == NONE
    assert row(api.capabilities("lite", repository_ok=True), "mount")["layers"] == {"driver": FULL, "repository": FULL}
    monkeypatch.setattr(api, "filesystem_drivers", lambda: {"fuse3": False})
    assert row(api.capabilities(), "mount")["effective"] == FALLBACK
    remote = api.capabilities("lite", None, {"range_reads": True})
    assert row(remote, "range reads")["effective"] == FULL and row(remote, "batch download")["effective"] == FALLBACK
    assert row(api.capabilities("lite", None, {}), "range reads")["effective"] == FALLBACK
    assert row(api.capabilities("lite", None, {"workload_tokens": True}), "workload tokens")["effective"] == NONE
    assert row(api.capabilities("main", None, {"workload_tokens": True}), "workload tokens")["effective"] == FULL


def test_the_cli_prints_levels_and_the_json_matches_the_published_schema(monkeypatch):
    run("enable")
    schema = core.load_contract_schema("driver-capabilities-1.0")
    out = run("capabilities", json_mode=True)
    assert out.exit_code == 0
    jsonschema.validate(data(out), schema)
    assert "gpu loading" in run("capabilities").output


def test_a_reachable_registry_contributes_its_driver_block(monkeypatch, tmp_path):
    from tests.driver.stubregistry import StubRegistry  # noqa: F401 - the stub also serves /api/health

    class Response:
        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

        def raise_for_status(self):
            pass

    import requests

    monkeypatch.setattr(requests, "get", lambda url, timeout: Response({"driver": {"range_reads": True}}))
    assert capabilities_service.remote_driver_block("http://x") == {"range_reads": True}
    monkeypatch.setattr(requests, "get", lambda url, timeout: Response({"version": "1"}))
    assert capabilities_service.remote_driver_block("http://x") == {}
    monkeypatch.setattr(requests, "get", lambda url, timeout: Response({"driver": "broken"}))
    assert capabilities_service.remote_driver_block("http://x") == {}

    def boom(url, timeout):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "get", boom)
    assert capabilities_service.remote_driver_block("http://x") == {}


def test_inside_a_repository_with_a_remote_the_layers_come_together(monkeypatch, tmp_path):
    from av_areas.system.service import capabilities as cmd_capabilities

    run("enable")
    monkeypatch.setattr(driver_base, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(cmd_capabilities, "repository_layer", lambda root: {"compatible": True})
    monkeypatch.setattr(cmd_capabilities, "remote_layer", lambda root: {"status": "reachable", "url": "http://x"})
    monkeypatch.setattr(capabilities_service, "remote_driver_block", lambda url: {"range_reads": True, "batch_download": True})
    report = data(run("capabilities", json_mode=True))
    assert row(report, "range reads")["layers"]["remote"] == FULL and row(report, "mount")["layers"]["repository"] == FULL
    monkeypatch.setattr(cmd_capabilities, "remote_layer", lambda root: {"status": "unknown", "url": "http://x"})
    assert "remote" not in row(data(run("capabilities", json_mode=True)), "range reads")["layers"]


def test_the_ipc_schema_accepts_real_frames_and_refuses_broken_ones():
    from av_driver.core import ipc

    schema = core.load_contract_schema("driver-ipc-1.0")
    secret = b"k" * 32
    request = {"v": 1, "id": 1, "method": "ping", "params": {}, "nonce": 5, "ts": 1, "mac": ipc.sign_request(secret, "ping", {}, 5, 1)}
    answer = {"ok": True, "id": 1, "result": {"pong": True}, "mac": ipc.sign_answer(secret, 1, True, {"pong": True})}
    jsonschema.validate(request, schema)
    jsonschema.validate(answer, schema)
    for broken in ({**request, "mac": "xyz"}, {**request, "extra": 1}, {**answer, "ok": "yes"}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(broken, schema)
    from av_driver.core import runtime

    published = {name: {"timeout_s": method.timeout, "agents": method.agents} for name, method in runtime.Runtime().methods().items()}
    assert schema["x-methods"] == published


def test_av_capabilities_gets_a_driver_row(monkeypatch):
    import importlib.util

    from av_areas.system.service import capabilities as cmd_capabilities

    assert "Not installed" in cmd_capabilities.driver_status_text() or "Installed" in cmd_capabilities.driver_status_text()
    run("enable")
    assert cmd_capabilities.driver_status_text() == "Installed, active"
    run("off")
    assert cmd_capabilities.driver_status_text().startswith("Switched off")
    run("on")
    run("disable")
    assert "not enabled" in cmd_capabilities.driver_status_text()
    (api.driver_home() / "state.json").write_text("{broken")
    assert "not enabled" in cmd_capabilities.driver_status_text()
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert cmd_capabilities.driver_status_text().startswith("Not installed")
    assert json.dumps(cmd_capabilities.software_layer())


def test_libfuse_3_is_found_under_any_version_number(tmp_path):
    from av_driver import api

    assert not api._has_fuse3((str(tmp_path),))
    (tmp_path / "x86_64-linux-gnu").mkdir()
    (tmp_path / "x86_64-linux-gnu" / "libfuse3.so.4").write_bytes(b"")
    assert api._has_fuse3((str(tmp_path),))

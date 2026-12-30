"""The Python API's smaller paths: what it asks the runtime, what it refuses, and what it says."""
from __future__ import annotations

import types

import pytest

from av_driver import api
from av_driver.core import config as config_mod
from av_driver.core import ipc
from av_driver.core import state as state_mod
from av_driver.errors import DriverError


@pytest.fixture
def runtime(monkeypatch):
    """A running runtime that answers what `answers` holds and notes what it was asked."""
    calls: list[tuple[str, dict]] = []
    answers: dict[str, dict] = {}

    class Client:
        def __init__(self, *_, **__):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def call(self, method, params=None):
            calls.append((method, dict(params or {})))
            return answers.get(method, {"done": method})

    monkeypatch.setattr(api.runtime_mod, "running", lambda: {"pid": 1})
    monkeypatch.setattr(api.runtime_mod, "ensure_runtime", lambda *a, **k: {})
    monkeypatch.setattr(ipc, "Client", Client)
    return types.SimpleNamespace(calls=calls, answers=answers)


def test_each_request_reaches_the_runtime_with_its_words(runtime, tmp_path):
    assert api.overlay_diff("m") == {"done": "diff"}
    assert api.overlay_commit("m", "msg", branch="b", push=True, allow_open=True) == {"done": "commit"}
    assert api.sync("m") == {"done": "sync"} and api.refresh("m") == {"done": "refresh"}
    assert api.adopt("m", str(tmp_path), "msg") == {"done": "adopt"}
    assert api.overlay_discard("m") == {"done": "discard"}
    assert api.hint("m", "sequential") == {"done": "hint"}
    assert api.unmount("m", discard=True) == {"done": "unmount"}
    assert [method for method, _ in runtime.calls] == ["diff", "commit", "sync", "refresh", "adopt", "discard", "hint", "unmount"]
    assert runtime.calls[1][1] == {"target": "m", "message": "msg", "branch": "b", "push": True, "allow_open": True, "into": None}


def test_without_a_runtime_there_is_nothing_to_ask(monkeypatch):
    monkeypatch.setattr(api.runtime_mod, "running", lambda: None)
    assert api.mounts() == []
    for ask in (lambda: api.unmount("m"), lambda: api.overlay_diff("m")):
        with pytest.raises(DriverError, match="nothing is mounted"):
            ask()


def test_a_data_source_is_mounted_with_the_credentials_of_this_program(runtime, tmp_path, monkeypatch):
    state_mod.enable(["fs"])
    name = next(iter(api.storage.data_sources().VARIABLES))
    monkeypatch.setenv(name, "value")
    monkeypatch.setattr(api.mountpoint, "problem", lambda path, root: "")
    api.mount(str(tmp_path / "m"), source=str(tmp_path / "data"))
    method, spec = runtime.calls[-1]
    assert method == "mount" and spec["env"][name] == "value" and spec["source"] == str(tmp_path / "data")
    api.mount(str(tmp_path / "m"), source="s3://bucket/prefix", allow_private=True)
    assert runtime.calls[-1][1]["source"] == "s3://bucket/prefix" and runtime.calls[-1][1]["allow_private"] is True
    api.mount(str(tmp_path / "m"), repo="remote://p", repo_spec=lambda: {"kind": "remote", "url": "u"})
    assert runtime.calls[-1][1]["repo"] == {"kind": "remote", "url": "u"}
    with pytest.raises(DriverError, match="resolved registry"):
        api.mount(str(tmp_path / "m"), repo="remote://p")
    with pytest.raises(DriverError, match="--repo or --source"):
        api.mount(str(tmp_path / "m"))


def test_where_a_file_came_from_is_asked_of_the_mount_that_holds_it(runtime, tmp_path):
    runtime.answers["mounts"] = {"mounts": [{"id": "one", "path": str(tmp_path / "m")}]}
    runtime.answers["provenance"] = {"commit": "c"}
    assert api.provenance(str(tmp_path / "m" / "d" / "f.bin")) == {"commit": "c"}
    assert runtime.calls[-1] == ("provenance", {"target": "one", "file": "d/f.bin"})
    with pytest.raises(DriverError, match="not a file in a mounted folder"):
        api.provenance(str(tmp_path / "elsewhere"))


def test_restore_takes_the_newest_point_when_none_is_named(runtime):
    runtime.answers["restore"] = {"points": []}
    with pytest.raises(DriverError, match="no restore point"):
        api.restore_points("m", "restore")
    runtime.answers["restore"] = {"points": [{"id": 7}]}
    api.restore_points("m", "restore")
    assert runtime.calls[-1] == ("restore", {"target": "m", "action": "restore", "number": 7})


def test_the_metrics_endpoint_is_switched_and_read(runtime, driver_home):
    with pytest.raises(DriverError, match="not enabled"):
        api.metrics(listen="127.0.0.1:0")
    state_mod.enable(["core"])
    runtime.answers["metrics"] = {"listening": "127.0.0.1:9", "text": "av_driver_mounts 0"}
    on = api.metrics(listen="127.0.0.1:9")
    assert on["enabled"] and on["listening"] == "127.0.0.1:9" and on["text"] == "av_driver_mounts 0"
    off = api.metrics(off=True)
    assert off["enabled"] is False and runtime.calls[-1] == ("metrics", {"apply": True})


def test_switching_on_starts_at_login_when_asked(monkeypatch):
    enabled: list[str] = []
    monkeypatch.setattr(api.autostart, "enable", lambda: enabled.append("yes"))
    monkeypatch.setattr(api.explorer_mod, "restore", lambda: enabled.append("menu"))
    real = config_mod.effective_settings
    monkeypatch.setattr(api.config_mod, "effective_settings", lambda config: {**real(config), "start_at_login": True})
    api.switch_on()
    assert enabled == ["yes", "menu"]
    monkeypatch.setattr(api.explorer_mod, "install", lambda: ["entry"])
    monkeypatch.setattr(api.explorer_mod, "remove", lambda: 1)
    assert api.explorer("install") == {"installed": True, "entries": ["entry"]}
    assert api.explorer("remove") == {"installed": False, "removed": 1}


@pytest.mark.parametrize("kind, blocks, says", [("layered", None, "single tensors"), ("chunked", None, "chunks"),
                                                ("whole", "d" * 64, "1 MiB blocks"), ("whole", None, "the whole file")])
def test_what_partial_reading_a_file_allows(kind, blocks, says):
    entry = types.SimpleNamespace(kind=kind, blocks=blocks, size=4, type="data", pieces=(types.SimpleNamespace(digest="e" * 64, blocks=None),))
    repository = types.SimpleNamespace(resolve=lambda ref: types.SimpleNamespace(commit="c" * 64, files={"f": entry}),
                                       objects=types.SimpleNamespace())
    assert says in api.inspect_file(repository, "f")["partial_access"]
    with pytest.raises(DriverError, match="is not in"):
        api.inspect_file(repository, "g")


def test_learning_repair_and_safe_mode_answer(tmp_path):
    assert api.learning("off")["on"] is False and api.learning("on")["on"] is True
    api.learning("clear")
    assert api.repair("off")["on"] is False and api.repair("on")["on"] is True
    api.repair("run")
    assert api.safe_mode()["safe"] is False and api.safe_mode("leave")["safe"] is False


def test_the_kernel_module_is_planned_only_where_it_can_be_used(monkeypatch):
    from av_driver import kernel

    monkeypatch.setattr(kernel, "status", lambda: {"available": False, "note": "not here"})
    with pytest.raises(DriverError, match="not here"):
        api.kernel_plan("install")
    assert api.kernel_status()["note"] == "not here"


def test_addresses_are_not_opened_while_switched_off(monkeypatch):
    with pytest.raises(DriverError, match="not enabled"):
        api.open_address("av://p@main/f")
    state_mod.switch_off()
    with pytest.raises(DriverError, match="switched off"):
        api.open_address("av://p@main/f")


def test_sharing_between_computers_needs_an_address_and_the_module(tmp_path, monkeypatch):
    state_mod.enable(["peer"])
    monkeypatch.setattr(api.runtime_mod, "ensure_runtime", lambda *a, **k: {})
    with pytest.raises(DriverError, match="--listen"):
        api.peer_code()
    api.peer_listen("127.0.0.1:47001")
    offer = api.peer_code()
    assert offer["address"] == "127.0.0.1:47001" and api.peer_offer(offer["code"])["address"] == offer["address"]
    with pytest.raises(DriverError, match="not shared"):
        api.peer_unshare("nothing")
    with pytest.raises(DriverError):
        api.peer_revoke("nobody")
    with pytest.raises(DriverError, match="fabric module"):
        api.fabric_status()
    state_mod.enable(["fabric"])
    assert api.fabric_status() == {"joined": False, "members": []}
    with pytest.raises(DriverError, match="in no group"):
        api.fabric_leave()
    with pytest.raises(DriverError, match="or with --registry"):
        api.fabric_join("127.0.0.1:47002")
    with pytest.raises(DriverError, match="revoked by"):
        api.fabric_revoke("x")
    api.fabric_create("127.0.0.1:47002", "one")
    assert api.fabric_status()["joined"] and api.fabric_token()["token"]
    assert api.fabric_leave()["left"]

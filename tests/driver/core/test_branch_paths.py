"""The other side of decisions that the usual runs take only one way."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver import api
from av_driver.accel import loader, sharing
from av_driver.fs import manager as manager_mod
from av_driver.core import runtime as runtime_mod


def test_clearing_the_cache_passes_over_folders_among_the_hot_copies(monkeypatch, tmp_path):
    (tmp_path / "hot" / "inner").mkdir(parents=True)
    (tmp_path / "hot" / "copy.tmp").write_bytes(b"123")
    cache = SimpleNamespace(root=tmp_path, used=lambda: 0, evict=lambda size: [], close=lambda: None)
    monkeypatch.setattr(api, "open_cache", lambda: cache)
    clear = api.cache_clear
    assert clear() == {"dropped": 0, "freed_bytes": 0} and (tmp_path / "hot" / "inner").is_dir()


def test_a_receipt_of_a_running_mount_comes_from_the_runtime(driver_home, monkeypatch):
    (driver_home / "receipts").mkdir(parents=True)
    (driver_home / "receipts" / "m1.json").write_text("{}")
    monkeypatch.setattr(runtime_mod, "running", lambda: {"pid": 1})
    monkeypatch.setattr(api, "mounts", lambda: [{"id": "m1", "name": None, "path": "p"}])
    monkeypatch.setattr(api, "_call", lambda method, params: {"asked": method})
    assert api.receipt("m1") == {"asked": "receipt"}


@pytest.mark.parametrize("listen", [True, False])
def test_sharing_starts_the_runtime_only_when_this_computer_listens(driver_home, monkeypatch, tmp_path, listen):
    from av_driver.peer import store

    started = []
    api.enable(["peer"])
    monkeypatch.setattr(store, "share", lambda project, root: None)
    monkeypatch.setattr(store, "load", lambda: {"listen": "1.2.3.4:1" if listen else ""})
    monkeypatch.setattr(runtime_mod, "ensure_runtime", lambda: started.append(1))
    monkeypatch.setattr(api.storage, "open_repository", lambda path: SimpleNamespace(project_id="p", root=tmp_path))
    assert api.peer_share(str(tmp_path))["project_id"] == "p" and bool(started) is listen


def test_a_quantized_tensor_without_exact_bytes_is_left_out():
    tensors = {"a": SimpleNamespace(exact=False, dtype="Q4", shape=(1,), size=4)}
    assert loader._from_gguf(SimpleNamespace(tensors=tensors)).tensors == {}


def test_a_shared_model_without_a_session_and_an_owner_that_ended_already():
    closed = []
    shared = sharing.SharedModel({"t": SimpleNamespace(free=lambda: closed.append("t"))}, True,
                                 connection=SimpleNamespace(close=lambda: closed.append("c")))
    shared.close()
    assert closed == ["t", "c"]
    owner = object.__new__(next(v for v in vars(sharing).values() if isinstance(v, type) and hasattr(v, "serve") and hasattr(v, "end")))
    owner.ended = SimpleNamespace(is_set=lambda: True, set=lambda: closed.append("again"))
    owner.end(None)
    assert "again" not in closed


def test_leftover_mounts_are_released_once_per_folder(monkeypatch):
    records = [{"path": "kept", "runtime": 5}, {"path": "kept", "runtime": 0}, {"path": "none", "runtime": 0}]
    written = []
    monkeypatch.setattr(manager_mod, "read_records", lambda: records)
    monkeypatch.setattr(manager_mod, "write_records", written.extend)
    monkeypatch.setattr(manager_mod, "default_adapter", lambda name: None)
    monkeypatch.setattr("av_driver.core.runtime.another_runtime", lambda pid: pid == 5)
    assert manager_mod.release_stale() == ["none"] and written == records[:1]

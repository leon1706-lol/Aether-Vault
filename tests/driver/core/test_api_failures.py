"""Sealed jobs, pairing and groups when something is missing or goes wrong."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from av_driver import api, jobs
from av_driver.core import state as state_mod
from av_driver.errors import DriverError
from av_sdk import storage
from tests.driver.core.test_jobs import _open
from tests.driver.filesystem.test_manager import home, repo  # noqa: F401


def pins():
    cache = api.open_cache()
    try:
        return cache._db.execute("select count(*) from pins").fetchone()[0]
    finally:
        cache.close()


def test_sealing_needs_the_cache_module_and_enough_room(home, repo, tmp_path, monkeypatch):  # noqa: F811
    out = str(tmp_path / "job.json")
    with monkeypatch.context() as patched:
        patched.setattr(state_mod, "load", lambda: {"modules": ["core"]})
        with pytest.raises(DriverError, match="enable cache"):
            api.job_seal(_open(repo), "s", "HEAD", str(repo), out)
    real = api.open_cache

    def small():
        cache = real()
        cache.budget = 1
        return cache

    monkeypatch.setattr(api, "open_cache", small)
    with pytest.raises(DriverError, match="of cache"):
        api.job_seal(_open(repo), "s", "HEAD", str(repo), out)


def test_a_failed_seal_leaves_nothing_protected(home, repo, tmp_path, monkeypatch):  # noqa: F811
    def full(*_a):
        raise DriverError("disk_full", "no room")

    monkeypatch.setattr(jobs, "finish", full)
    with pytest.raises(DriverError, match="no room"):
        api.job_seal(_open(repo), "s", "HEAD", str(repo), str(tmp_path / "job.json"))
    assert pins() == 0


def test_the_receipt_of_a_run_is_signed_and_a_bad_one_is_reported(home, repo, tmp_path, monkeypatch):  # noqa: F811
    out = tmp_path / "job.json"
    api.job_seal(_open(repo), "s", "HEAD", str(repo), str(out))
    monkeypatch.setattr(api, "mount", lambda path, *a, **k: {"id": "m1"})
    monkeypatch.setattr(api, "unmount", lambda key: {})
    monkeypatch.setattr(api, "receipt", lambda key: {"files": [], "signature": "old"})
    monkeypatch.setattr(jobs, "run_command", lambda command, path: 0)
    monkeypatch.setattr(storage, "sign_document", lambda document, root: {"key": "k", "value": "v"})
    api.job_run(str(out), ["x"], _open(repo))
    written = json.loads(jobs.receipt_path(out).read_text(encoding="utf-8"))
    assert written["signature"] == {"key": "k", "value": "v"}
    monkeypatch.setattr(storage, "verify_document", lambda document: (False, "wrong key"))
    monkeypatch.setattr(api.receipts_mod, "load", lambda path: written)
    checked = api.job_verify(str(out), None)
    assert not checked["ok"] and "wrong key" in checked["problems"][-1]

    def gone(_commit):
        raise DriverError("not_found", "that commit is not here")

    assert "not here" in api.job_verify(str(out), SimpleNamespace(resolve=gone))["problems"][0]


def test_pairing_and_sharing_start_the_runtime_when_this_computer_listens(repo, monkeypatch):  # noqa: F811
    started, shared = [], []
    client = SimpleNamespace(pair=lambda *a, **k: {"name": "other"})
    data = {"listen": "10.0.0.2:8737", "shares": {"p": "x"}}
    store = SimpleNamespace(load=lambda: data, share=lambda *a: shared.append(a))
    monkeypatch.setattr(api, "_peers", lambda: (client, store))
    monkeypatch.setattr(api.runtime_mod, "ensure_runtime", lambda: started.append(1))
    assert api.peer_pair("code") == {"name": "other"}
    repository = _open(repo)
    monkeypatch.setattr(storage, "open_repository", lambda path: SimpleNamespace(project_id="p", root=repository.root))
    assert api.peer_share(str(repo))["project_id"] == "p" and len(started) == 2 and shared
    monkeypatch.setattr(storage, "open_repository", lambda path: SimpleNamespace(project_id="", root=repository.root))
    with pytest.raises(DriverError, match="no project id"):
        api.peer_share(str(repo))


def test_joining_a_group_through_the_registry(monkeypatch):
    joined = []
    group = SimpleNamespace(join_registry=lambda *a: joined.append(a))
    monkeypatch.setattr(api, "_fabric", lambda: (None, group))
    monkeypatch.setattr(api, "_listen_checked", lambda listen: listen)
    monkeypatch.setattr(api, "_started", lambda: None)
    monkeypatch.setattr(api, "fabric_status", lambda: {"joined": True})
    assert api.fabric_join("10.0.0.2:8738", registry="http://reg", name="n")["joined"]
    assert joined == [("http://reg", "n", "10.0.0.2:8738", 2)]


def test_the_doctor_releases_mounts_of_a_runtime_that_is_gone(monkeypatch):
    from av_driver.fs import manager as manager_mod

    monkeypatch.setattr(manager_mod, "read_records", lambda: [{"id": "a"}])
    monkeypatch.setattr(manager_mod, "release_stale", lambda: ["p"])
    assert "released 1 mount(s) of a runtime that is gone" in api.doctor(fix=True)["fixed"]

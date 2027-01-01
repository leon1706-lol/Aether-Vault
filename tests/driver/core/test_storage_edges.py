"""The storage contract's answers when something is missing, refused or broken."""
from __future__ import annotations

import builtins
import types

import pytest

from av_sdk import storage
from _engine_patch import patch_engine  # noqa: E402


class Response:
    def __init__(self, status: int = 200, body=None, text: str = "no") -> None:
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"status {self.status_code}")


def _client(**methods):
    def broken(*_, **__):
        raise OSError("the registry is gone")

    session = types.SimpleNamespace(headers={}, get=broken, post=broken)
    client = types.SimpleNamespace(session=session, server_url="http://r", _timeout=5, get_commit=broken, list_commits=broken,
                                   list_refs=broken)
    for name, value in methods.items():
        setattr(client, name, value)
    return client


def _remote(client) -> storage.RemoteRepository:
    return storage.RemoteRepository(client, {"project_id": "p", "project_name": "n"}, {})


def test_a_gguf_header_with_a_crooked_alignment_is_refused(monkeypatch):
    monkeypatch.setattr(storage.gguf_header, "layout", lambda header: (8, 3, []))
    with pytest.raises(storage.StorageError, match="power of two"):
        storage.gguf_tensors(b"GGUF")


def test_a_lost_object_is_asked_of_the_registry(tmp_path, monkeypatch):
    from av_engine import sync

    digest = "a" * 64
    target = tmp_path / "object"
    patch_engine(monkeypatch, "resolve_remote", lambda root: (None, None))
    assert storage._fetch_from_registry(tmp_path, digest, target) is False
    patch_engine(monkeypatch, "resolve_remote", lambda root: ("http://r", "t"))
    monkeypatch.setattr(sync, "_download_and_pack", lambda client, root, wanted: target.write_bytes(b"wrong"))
    assert storage._fetch_from_registry(tmp_path, digest, target) is False and not target.exists()
    monkeypatch.setattr(storage.integrity, "object_is_sound", lambda root, wanted, path: True)
    assert storage._fetch_from_registry(tmp_path, digest, target) is True
    monkeypatch.setattr(sync, "_download_and_pack", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    assert storage._fetch_from_registry(tmp_path, digest, target) is False


def test_a_word_that_is_no_address_is_refused(monkeypatch):
    from av_cli import driver_repo

    monkeypatch.setattr(driver_repo, "remote_spec", lambda spec, root: None)
    with pytest.raises(storage.StorageError, match="not a remote://"):
        storage.remote_spec("elsewhere", None)


def test_without_the_compiled_part_only_the_portable_kernel_exists(monkeypatch):
    real = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name == "aether_core":
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    assert storage.ungroup_backends() == ["python"]


@pytest.mark.parametrize("answer, says", [(Response(401), "refused this credential"), (Response(500), "refused: no"),
                                          (None, "cannot be asked")])
def test_what_the_fabric_routes_refuse(monkeypatch, answer, says):
    import requests

    def request(*_, **__):
        if answer is None:
            raise requests.ConnectionError("down")
        return answer

    monkeypatch.setattr(requests, "request", request)
    with pytest.raises(storage.StorageError, match=says):
        storage.fabric_registry("https://r", "t", "/api/fabric/join", {})
    with pytest.raises(storage.StorageError, match="not a fabric route"):
        storage.fabric_registry("https://r", "t", "/api/other")


def test_a_commit_that_cannot_be_read_holds_nothing(tmp_path):
    folder = tmp_path / ".av" / "commits"
    folder.mkdir(parents=True)
    repository = storage.Repository(tmp_path, {})
    assert repository.commit_digests("short") == frozenset()
    (folder / f"{'b' * 64}.json").write_bytes(b"{torn")
    assert repository.commit_digests("b" * 64) == frozenset() and repository.commit_digests("c" * 64) == frozenset()
    assert repository.recent_commits() == ["b" * 64]
    assert storage.Repository(tmp_path / "empty", {}).recent_commits() == []


def test_a_registry_that_does_not_answer_is_reported():
    remote = _remote(_client())
    assert remote.driver_event({"event": "mount"}) is False
    for ask in (lambda: remote.recent_commits(), lambda: remote.branches(), lambda: remote.commit_signed("a" * 64)):
        with pytest.raises(storage.StorageError):
            ask()


def test_what_a_reachable_registry_says(monkeypatch):
    from av_core import signing

    client = _client(list_commits=lambda project, limit: [{"hash": "a" * 64}, {"commit_hash": "b" * 64}],
                     list_refs=lambda project_id: {"p/main": "a" * 64, "p/tags/v1": "b" * 64, "other/main": "c" * 64},
                     get_commit=lambda digest: {"signature": {}})
    client.session.post = lambda url, json, timeout: Response(200, {"recorded": True})
    remote = _remote(client)
    assert remote.branches() == {"main": "a" * 64} and remote.tags() == {"v1": "b" * 64}
    assert remote.recent_commits(1) == ["a" * 64]
    assert remote.driver_event({"event": "mount"}) is True
    monkeypatch.setattr(signing, "verify_signature", lambda row: (True, ""))
    assert remote.commit_signed("a" * 64) is True
    monkeypatch.setattr(signing, "verify_signature", lambda row: (_ for _ in ()).throw(signing.SigningUnavailable("no key support")))
    with pytest.raises(storage.StorageError, match="no key support"):
        remote.commit_signed("a" * 64)
    remote.renew("fresh")
    assert client.session.headers["Authorization"] == "Bearer fresh"


def test_the_company_policy_of_a_registry(monkeypatch):
    client = _client()
    client.session.get = lambda url, timeout: Response(404)
    assert storage._driver_policy(client) == {}
    client.session.get = lambda url, timeout: Response(200, {"policy": {"modes": ["read-only"]}})
    assert storage._driver_policy(client) == {"modes": ["read-only"]}
    client.session.get = lambda url, timeout: Response(500)
    with pytest.raises(storage.StorageError):
        storage._driver_policy(client)


def test_a_remote_ref_is_named_without_reading_its_commit():
    class Client:
        class session:
            headers = {"Authorization": "Bearer avw_token"}

        def get_ref_full(self, name):
            if name.endswith("gone"):
                raise ConnectionError("no route")
            return {"commit_hash": "a" * 64} if name == "p1/main" else None

    remote = storage.RemoteRepository(Client(), {"project_id": "p1"}, {})
    assert remote.commit_of("main") == "a" * 64 and Client.session.headers["X-AV-Commit"] == "a" * 64
    assert remote.commit_of("b" * 64) == "b" * 64 and remote.has_commit("b" * 64)
    with pytest.raises(storage.StorageError, match="no branch or tag"):
        remote.commit_of("nope")
    with pytest.raises(storage.StorageError):
        remote.commit_of("gone")

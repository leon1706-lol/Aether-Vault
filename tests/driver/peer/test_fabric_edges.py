"""Failures inside a group: an owner that cannot say, a node that cannot be reached, a repository that is gone."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fabric import client, service
from av_driver.peer import store
from av_sdk import storage


def refuse(*args, **kwargs):
    raise DriverError("unavailable_offline", "the group's owner cannot be reached")


def test_a_grant_that_cannot_be_had_is_no_grant(monkeypatch):
    monkeypatch.setattr(client, "authority", refuse)
    assert client.Grants(lambda: 0.0).get({}, "p", "c" * 64) is None


def test_a_node_that_cannot_be_reached_takes_no_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(client, "homes", lambda state, digest, extra=0: [{"address": "127.0.0.1:1"}])
    monkeypatch.setattr(client.group, "load", lambda: {"authority": ""})
    monkeypatch.setattr(client.group, "node_identity", refuse)
    kept = tmp_path / "piece"
    kept.write_bytes(b"x")
    assert client.give("a" * 64, kept, {}) == 0


def test_a_shared_repository_that_is_gone_is_passed_over(monkeypatch, tmp_path):
    monkeypatch.setattr(client, "own_copy", lambda digest: None)
    monkeypatch.setattr(store, "load", lambda: {"shares": {"p": str(tmp_path / "gone")}})

    def gone(root):
        raise storage.StorageError("not_a_repo", "gone", "not_a_repo")

    monkeypatch.setattr(storage, "open_repository", gone)
    assert service.FabricService._have(object.__new__(service.FabricService), "a" * 64) is None


def test_a_heartbeat_that_fails_is_remembered(monkeypatch):
    monkeypatch.setattr(client, "heartbeat", refuse)
    host = service.Host()
    host.beat()
    assert "cannot be reached" in host.problem


def test_a_node_without_room_refuses_a_copy_and_keeps_nothing(tmp_path, monkeypatch):
    import hashlib

    from av_driver import api
    from av_driver.cache.store import Cache
    from av_driver.errors import DriverError
    from av_driver.fabric import service

    data = b"z" * 1000
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(api, "open_cache", lambda: Cache(tmp_path / "cache", budget_bytes=10))
    with pytest.raises(DriverError) as caught:
        service.keep_copy(digest, iter([data]))
    assert caught.value.reason == "disk_full"
    assert not list((tmp_path / "cache" / "partial").iterdir()) and not (tmp_path / "cache" / "objects" / digest[:2]).exists()


def test_an_operation_nobody_knows_is_answered_like_a_missing_object(monkeypatch):
    from av_driver.fabric import group, service
    from av_driver.peer import server

    monkeypatch.setattr(group, "load", lambda: {"role": "member"})
    host = service.FabricService()
    monkeypatch.setattr(host, "_member", lambda state, shown: {"fingerprint": "f"})
    assert host.handle(b"shown", {"op": "nonsense"}) == server.MISSING


def test_a_node_serves_the_copy_it_keeps_itself():
    from av_driver.core.files import driver_home

    digest = "ab" * 32
    kept = driver_home() / "cache" / "objects" / digest[:2] / digest[2:]
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(b"kept here")
    assert service.FabricService()._have(digest) == kept


def test_a_copy_stops_being_written_at_the_free_space_floor(tmp_path, monkeypatch):
    """What is sent is only known to be wrong at its end: an endless sender must not fill the disk on the way there."""
    from av_driver import api
    from av_driver.cache.store import Cache

    monkeypatch.setattr(api, "open_cache", lambda: Cache(tmp_path / "cache", budget_bytes=1 << 30, min_free_bytes=1 << 62))

    def endless():
        while True:
            yield b"j" * 1024

    with pytest.raises(DriverError) as caught:
        service.keep_copy("a" * 64, endless())
    assert caught.value.reason == "disk_full" and not list((tmp_path / "cache" / "partial").iterdir())

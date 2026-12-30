"""Small branches of the direct read and of what stands in front of a source."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs import host, manager
from av_driver.rules import handover
from av_sdk.storage import StorageError


def test_a_failing_source_is_reported_in_the_drivers_terms():
    class Service:
        def read_into(self, *a):
            raise StorageError("gone", "not_found")

    entry = type("Entry", (), {"pieces": [type("Piece", (), {"size": 4, "digest": "a" * 64, "blocks": None})()], "blocks": None})()
    with pytest.raises(DriverError):
        host.read_entry_into(entry, Service(), None, 0, memoryview(bytearray(4)))


def test_peers_and_the_fabric_stand_in_front_only_where_they_apply(monkeypatch):
    from av_driver.fabric import client as fabric
    from av_driver.peer import cluster

    monkeypatch.setattr(cluster, "around", lambda objects, repository, commit: ("cluster", objects))
    monkeypatch.setattr(fabric, "around", lambda objects, project, commit: ("fabric", objects))
    repository = type("Repository", (), {"project_id": "p"})()
    monkeypatch.delenv("AV_PEER_CLUSTER", raising=False)
    monkeypatch.setattr(manager.state_mod, "load", lambda: {"modules": []})
    assert manager._with_neighbours("source", repository, "c") == "source"
    monkeypatch.setenv("AV_PEER_CLUSTER", "1")
    monkeypatch.setattr(manager.state_mod, "load", lambda: {"modules": ["fabric"]})
    assert manager._with_neighbours("source", repository, "c") == ("fabric", ("cluster", "source"))


def test_a_download_that_did_not_hash_to_its_name_is_not_vouched_for():
    held = {"part"}
    handover.arrived(held, "part", "a" * 64, "b" * 64)
    assert not held and not handover.take(held, "part")

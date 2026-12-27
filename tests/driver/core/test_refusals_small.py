"""Short refusals: a missing filesystem driver, a read-only adapter, a join that names two ways in, an owner that is down."""
from __future__ import annotations

import ssl
from types import SimpleNamespace

import pytest

from av_driver import api
from av_driver.errors import DriverError
from av_driver.fabric import client
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager
from tests.driver.filesystem.test_manager import FakeAdapter, home  # noqa: F401


def test_no_filesystem_driver_and_a_read_only_one(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manager_mod, "default_adapter", lambda name: None)
    with pytest.raises(DriverError, match="no filesystem driver"):
        MountManager(wait=1).refusals({"path": str(home / "m")})
    adapter = FakeAdapter()
    adapter.writable = False
    with pytest.raises(DriverError, match="read-only"):
        MountManager(adapter, wait=1).refusals({"path": str(home / "m"), "mode": "overlay"})


def test_joining_a_group_needs_exactly_one_way_in(home, monkeypatch):  # noqa: F811
    api.enable(["fabric"])
    monkeypatch.setattr(api, "_listen_checked", lambda listen: listen)
    with pytest.raises(DriverError, match="token, or with"):
        api.fabric_join("127.0.0.1:1")


def test_an_owner_that_is_down_or_another_one(monkeypatch):
    link = object.__new__(client.OwnerLink)
    link.address, link.state = "127.0.0.1:1", {"authority": "", "owner": "right"}
    monkeypatch.setattr(client.group, "node_identity", lambda: None)

    class Other:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return SimpleNamespace(fingerprint=lambda: "wrong")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(client.peer_client, "Connection", Other)
    with pytest.raises(DriverError, match="another one"):
        link._ask({})

    def down(*args):
        raise ssl.SSLError("handshake")

    monkeypatch.setattr(client.peer_client, "Connection", down)
    with pytest.raises(DriverError, match="cannot be reached"):
        link._ask({})

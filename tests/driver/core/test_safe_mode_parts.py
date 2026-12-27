"""Safe mode stops every optional part, not only writing: the card, the kernel path, paired computers and the group."""
from __future__ import annotations

import types

import pytest

from av_driver.accel import loader
from av_driver.core import safemode, state
from av_driver.errors import DriverError
from av_driver.fabric import client as fabric_client
from av_driver.fabric import service as fabric_service
from av_driver.fs.manager import Mounted, MountManager
from av_driver.peer import cluster, source
from av_driver.peer import host as peer_host

from ..filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401


@pytest.fixture()
def safe(driver_home):
    for _ in range(3):
        safemode.record_crash("test")
    assert safemode.active()
    state.enable(["peer", "fabric"])


def test_no_card_and_no_neighbours(safe, monkeypatch):
    monkeypatch.delenv("AV_DRIVER_GPU", raising=False)
    assert loader.session_for("cuda:0") is None and loader.session_for("hip:0") is None
    assert peer_host.wanted() is None and source.active() is False
    objects = object()
    assert fabric_client.around(objects, "p", "c" * 64) is objects
    assert fabric_service.Host.wanted(types.SimpleNamespace()) is None
    assert cluster.around(objects, object(), "c" * 64, {cluster.SERVICE: "nodes"}) is objects


def test_no_kernel_path(home, repo, safe):  # noqa: F811
    adapter = FakeAdapter()
    adapter.name = "kernel"
    with pytest.raises(DriverError) as caught:
        MountManager(adapter, wait=5).mount(spec(home, repo))
    assert caught.value.reason == "safe_mode"
    MountManager._kernel_filter(None, Mounted.__new__(Mounted))  # returns before anything of the mount is looked at

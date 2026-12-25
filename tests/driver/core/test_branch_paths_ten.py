"""Rare paths: fallbacks when the machine refuses something, and waits that are usually not needed."""
from __future__ import annotations

import hashlib
import threading
import types

import pytest

from av_driver.compute import pools, topology
from av_driver.core import config as config_mod
from av_driver.errors import DriverError
from av_driver.fs import archives, overlay
from av_driver.fs.manager import MountManager
from av_driver.peer import client, server, store
from av_sdk import storage
from av_sdk.storage import FileEntry

from ..filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401
from ..peer.test_peer import digest, listening, paired, project, vault  # noqa: F401


def refuse(*args: object, **kwargs: object) -> None:
    raise OSError("not allowed here")


def test_a_thread_that_may_not_be_pinned_stays_where_it_is(monkeypatch):
    monkeypatch.setattr(pools.sys, "platform", "linux")
    monkeypatch.setattr(pools.os, "sched_setaffinity", refuse, raising=False)
    assert pools.pin_thread([0]) is False


def test_a_machine_that_does_not_say_which_cores_are_small_has_none(monkeypatch):
    monkeypatch.setattr(topology, "_windows_relation", refuse)
    monkeypatch.setattr(topology, "_linux_efficiency", refuse)
    monkeypatch.setattr(topology, "_linux_nodes", refuse)
    found = topology.detect()
    assert found.nodes == () and found.efficiency == ()


def test_a_driver_error_while_an_archive_is_read_stays_what_it_is():
    def read(entry: object, offset: int, length: int) -> bytes:
        raise DriverError("unavailable_offline", "the archive is not here")

    with pytest.raises(DriverError, match="not here"):
        archives.Archives(read).index(FileEntry("a.zip", 100, "h" * 64, "data", "raw", ()))


def test_a_new_file_never_takes_the_number_of_another():
    one = overlay.Overlay.__new__(overlay.Overlay)
    one._oplock, one._ino, one._path = threading.Lock(), {}, {2: "other"}
    assert one._ino_for("new") == 3 and one._ino_for("new") == 3


def test_unmounting_waits_for_reads_that_are_still_running(home, repo, monkeypatch):  # noqa: F811
    config = config_mod.load()
    config["settings"]["cpu.affinity"] = True  # transfer threads are placed
    config_mod.save(config)
    manager = MountManager(FakeAdapter(), wait=5)
    record = manager.mount(spec(home, repo))
    mounted = manager._find(record["path"])
    assert mounted.engine.placement is not None
    finish, answers = mounted.host.finish_unmount, [1]
    monkeypatch.setattr(mounted.host, "finish_unmount", lambda late: answers.pop() if answers else finish(late))
    manager.unmount(record["path"])
    assert not answers and manager.count() == 0


def test_a_neighbour_that_gives_slowly_still_gives_everything(vault, digest, tmp_path):  # noqa: F811
    mine = client.my_identity()
    served = server.PeerServer(mine, server.Paired(mine, "first"), "127.0.0.1", bytes_per_second=1 << 30)
    served.start()
    try:
        paired(served)
        store.share(project(vault), str(vault))
        part = client.Neighbours().fetch(project(vault), digest, tmp_path / "in")
        assert part is not None and hashlib.sha256(part.read_bytes()).hexdigest() == digest
    finally:
        served.stop()

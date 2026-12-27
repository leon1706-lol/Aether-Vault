"""Refresh, sync, adopt and restore points on mounts that are in the wrong state for them."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager
from tests.driver.filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401


def refused(says, call):
    with pytest.raises(DriverError, match=says):
        call()


def test_refusals_of_a_mounted_folder(home, repo, capsys):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    manager.mount(spec(home, repo))
    refused("read-only", lambda: manager.restore_points("m"))
    refused("not a write-back", lambda: manager.sync("m"))
    host = manager._find("m").host
    handle = host.open(host.lookup(1, "a.txt"))
    refused("close them first", lambda: manager.refresh("m"))
    host.release(handle)
    manager.unmount("m")
    manager.mount(spec(home, repo, mode="overlay"))
    host = manager._find("m").host
    handle = host.create(1, "new")
    host.release(handle)
    refused("commit or discard", lambda: manager.refresh("m"))

    def full(reason):
        raise OSError("disk full")

    host.save_point = full
    host.last_point = 0
    manager.tick()
    assert "disk full" in capsys.readouterr().err and host.last_point > 0
    manager.unmount("m", discard=True)


def test_the_same_name_cannot_be_taken_twice_even_in_a_race(home, repo):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    manager.mount(spec(home, repo))
    refused("already mounted", lambda: manager.refusals({"path": str(home / "other"), "name": "m"}))
    refused("write-back needs a local repository",
            lambda: manager_mod._writeback_branch({"ref": "w"}, None, {"kind": "remote"}, "on-demand"))
    manager.unmount("m")


def test_adopting_an_empty_data_folder_is_refused(home, repo, tmp_path):  # noqa: F811
    from types import SimpleNamespace

    manager = MountManager(FakeAdapter(), wait=5)
    host = SimpleNamespace(readdir=lambda folder: [])
    manager._mounted["e"] = SimpleNamespace(repository=None, host=host, record={"id": "e", "name": None, "path": "p"})
    refused("empty", lambda: manager.adopt("e", str(repo), "m"))

"""The mount manager with a stand-in adapter: records, name conflicts, unmounting and what happens when the adapter fails."""
from __future__ import annotations

import os
import threading

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_driver.fs.host import MountHost
from av_driver.fs.manager import MountManager, open_repo


class FakeAdapter:
    name = "fake"

    def __init__(self, fail=None, never_ready=False):
        self.fail, self.never_ready = fail, never_ready
        self.hosts: dict[str, MountHost] = {}
        self.stop = {}
        self.unmounted = []

    def available(self):
        return True

    def serve(self, host, point, ready):
        if self.fail:
            raise self.fail
        self.hosts[point] = host
        self.stop[point] = threading.Event()
        if not self.never_ready:
            ready()
        self.stop[point].wait(20)

    def unmount(self, point):
        self.unmounted.append(point)
        self.stop[point].set()


@pytest.fixture
def home(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("avhome")
    monkeypatch.setenv("AV_DRIVER_HOME", str(base / "driver"))
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    return base


@pytest.fixture
def repo(repo, home):
    (repo / "a.txt").write_bytes(b"alpha\n")
    for args in (["add", "a.txt"], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return repo


def spec(home, repo, name="m", **extra):
    point = home / name
    point.mkdir(exist_ok=True)
    return {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": name, **extra}


def test_mount_serves_the_commit_and_records_it(home, repo):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    assert record["adapter"] == "fake" and len(record["commit"]) == 64 and manager.count() == 1
    host = adapter.hosts[record["path"]]
    handle = host.open(host.lookup(1, "a.txt"))
    assert host.read(handle, 0, 100) == b"alpha\n"
    assert [r["id"] for r in manager_mod.read_records()] == [record["id"]]
    assert manager.listing()[0]["open_files"] == 1
    with pytest.raises(DriverError) as caught:
        manager.mount({**spec(home, repo), "name": "again"})
    assert caught.value.reason == "name_conflict"
    done = manager.unmount("m")
    assert done["id"] == record["id"] and manager.count() == 0 and manager_mod.read_records() == []
    assert adapter.unmounted == [record["path"]]


def test_find_by_path_id_and_unknown(home, repo):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    with pytest.raises(DriverError) as caught:
        manager.unmount("nothing")
    assert caught.value.reason == "not_found"
    manager.unmount(record["id"])
    record = manager.mount(spec(home, repo))
    manager.unmount(record["path"])


def test_a_failing_adapter_leaves_nothing_behind(home, repo):
    manager = MountManager(FakeAdapter(fail=RuntimeError("no device")), wait=5)
    with pytest.raises(DriverError) as caught:
        manager.mount(spec(home, repo))
    assert caught.value.reason == "mount_failed" and "no device" in str(caught.value)
    assert manager.count() == 0 and manager_mod.read_records() == []


def test_an_adapter_that_never_becomes_ready_times_out(home, repo):
    adapter = FakeAdapter(never_ready=True)
    manager = MountManager(adapter, wait=0.3)
    with pytest.raises(DriverError) as caught:
        manager.mount(spec(home, repo))
    assert caught.value.reason == "mount_failed" and "ready" in str(caught.value)
    for event in adapter.stop.values():
        event.set()


def test_refusals_before_anything_is_opened(home, repo, monkeypatch):
    manager = MountManager(FakeAdapter(), wait=1)
    with pytest.raises(DriverError) as caught:
        manager.mount({**spec(home, repo), "mode": "writeback"})
    assert caught.value.reason == "mount_failed"
    with pytest.raises(DriverError) as caught:
        manager.mount({**spec(home, repo), "path": str(repo / "inside")})
    assert caught.value.reason == "mountpoint_invalid"
    monkeypatch.setattr(manager_mod, "default_adapter", lambda name=None: None)
    with pytest.raises(DriverError) as caught:
        MountManager(None, wait=1).mount(spec(home, repo))
    assert caught.value.reason == "driver_required"
    with pytest.raises(DriverError):
        open_repo({"kind": "ftp"})


def test_unmount_all_discards_and_ends_every_mount(home, repo):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    manager.mount(spec(home, repo, name="a"))
    manager.mount(spec(home, repo, name="b"))
    manager.unmount_all()
    assert manager.count() == 0 and len(adapter.unmounted) == 2


def test_an_overlay_mount_commits_its_changes_and_starts_clean(home, repo):
    from av_sdk import storage

    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount({**spec(home, repo, name="work"), "mode": "overlay"})
    host = adapter.hosts[record["path"]]
    handle = host.create(1, "made.txt")
    host.write(handle, 0, b"made here")
    host.release(handle)
    host.unlink(1, "a.txt")
    assert manager.diff("work") == {"added": ["made.txt"], "modified": [], "removed": ["a.txt"]}
    with pytest.raises(DriverError) as caught:
        manager.unmount("work")
    assert caught.value.reason == "mount_failed"
    open_handle = host.open(host.lookup(1, "made.txt"))
    with pytest.raises(DriverError):
        manager.commit("work", "x")
    host.release(open_handle)
    done = manager.commit("work", "from the overlay")
    assert done["branch"] == "overlay/work" and storage.open_repository(repo).resolve("overlay/work").commit == done["commit"]
    assert manager.diff("work") == {"added": [], "modified": [], "removed": []} and manager.listing()[0]["commit"] == done["commit"]
    assert [n for n, *_ in host.readdir(1)] == ["made.txt"]
    with pytest.raises(DriverError):
        manager.commit("work", "again")
    host.unlink(1, "made.txt")
    assert manager.discard("work")["name"] == "work" and [n for n, *_ in host.readdir(1)] == ["made.txt"]
    manager.unmount("work")


def test_commit_and_diff_need_an_overlay_and_a_local_repository(home, repo):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    manager.mount(spec(home, repo, name="ro"))
    for call in (lambda: manager.diff("ro"), lambda: manager.discard("ro"), lambda: manager.commit("ro", "m")):
        with pytest.raises(DriverError) as caught:
            call()
        assert caught.value.reason == "read_only"
    manager.unmount("ro")
    other = manager.mount({**spec(home, repo, name="ov"), "mode": "overlay"})
    manager._mounted[other["id"]].local_root = None
    with pytest.raises(DriverError) as caught:
        manager.commit("ov", "m")
    assert "local repository" in str(caught.value)
    manager.unmount("ov")


def test_each_mount_is_found_by_its_own_path_and_name_only(home, repo, monkeypatch):
    """A path used to match every mount, so unmount and commit by path took the first one."""
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    first = manager.mount(spec(home, repo, "one"))
    second = manager.mount(spec(home, repo, "two", mode="overlay"))
    assert manager.diff(second["path"]) == manager.diff("two")
    with pytest.raises(DriverError, match="read-only mount"):
        manager.diff(first["path"])
    monkeypatch.chdir(home)
    assert manager.unmount(second["path"])["id"] == second["id"]
    assert [m["id"] for m in manager.listing()] == [first["id"]]
    with pytest.raises(DriverError, match="nothing is mounted"):
        manager.unmount(str(home / "elsewhere"))
    manager.unmount(os.path.relpath(first["path"]))
    assert manager.count() == 0


def test_with_the_cache_module_off_pieces_live_only_while_mounted(home, repo):
    from av_driver import api
    from av_driver.core import state

    api.enable(["fs"])
    api.disable(["cache"])
    assert "cache" not in state.load()["modules"]
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    mounted = manager.mount(spec(home, repo, "one"))
    folders = list((driver_home() / "tmp").iterdir())
    assert [f.name for f in folders] == [f"{os.getpid()}-{mounted['id']}"]
    manager.unmount("one")
    assert not folders[0].exists()

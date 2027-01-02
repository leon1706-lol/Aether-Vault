"""The mount manager with a stand-in adapter: records, name conflicts, unmounting and what happens when the adapter fails."""
from __future__ import annotations

import types
import json
import os
import shutil
import subprocess
import sys
import threading
from unittest import mock
from dataclasses import replace

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_sdk import storage
from av_driver.fs.host import MountHost
from av_driver.fs.manager import MountManager, open_repo


class FakeAdapter:
    name = "fake"

    def __init__(self, fail=None, never_ready=False):
        self.fail, self.never_ready = fail, never_ready
        self.hold = 20.0  # seconds after which a stand-in mount ends by itself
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
        self.stop[point].wait(self.hold)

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


def test_a_mount_that_arrives_after_it_was_given_up_is_taken_down(home, repo):
    """The filesystem driver may finish long after the wait; nothing then would own that folder."""
    released, gone = threading.Event(), threading.Event()

    class Late(FakeAdapter):
        def serve(self, host, point, ready):
            self.hosts[point], self.stop[point] = host, threading.Event()
            released.wait(20)
            ready()  # the folder appears now
            self.stop[point].wait(20)
            gone.set()

        def unmount(self, point):
            self.unmounted.append(point)
            if released.is_set():  # before that there is nothing to remove
                self.stop[point].set()

    adapter = Late()
    manager = MountManager(adapter, wait=0.3)
    with mock.patch.object(manager_mod.threading.Thread, "join", lambda self, timeout=None: None):
        with pytest.raises(DriverError):
            manager.mount(spec(home, repo))
    released.set()  # only now does the folder appear: a loaded machine cannot make it arrive in time
    assert gone.wait(10), "the late mount stayed up"
    assert len(adapter.unmounted) >= 2 and manager.count() == 0


def test_a_folder_of_this_process_is_never_looked_into_again(home, repo, monkeypatch):
    """Listing a folder the same process serves stalls all of its requests, so it is refused by path alone."""
    manager = MountManager(FakeAdapter(), wait=1)
    first = spec(home, repo)
    manager.mount(first)
    monkeypatch.setattr(manager_mod.mountpoint, "problem", lambda *a: pytest.fail("the mounted folder was looked into"))
    for again, reason in (({**first, "name": "other"}, "name_conflict"),
                          ({**first, "path": os.path.join(first["path"], "sub"), "name": "third"}, "mountpoint_invalid")):
        with pytest.raises(DriverError) as caught:
            manager.mount(again)
        assert caught.value.reason == reason
    with pytest.raises(DriverError) as caught:
        manager.mount({**first, "path": first["path"] + "x"})  # the same name elsewhere
    assert caught.value.reason == "name_conflict"
    manager.unmount_all()


def test_refusals_before_anything_is_opened(home, repo, monkeypatch):
    manager = MountManager(FakeAdapter(), wait=1)
    with pytest.raises(DriverError) as caught:
        manager.mount({**spec(home, repo), "mode": "bogus"})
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
    assert done["branch"] == "overlay-work" and storage.open_repository(repo).resolve("overlay-work").commit == done["commit"]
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


def big(repo, name="w.bin", size=300_000):
    (repo / name).write_bytes(os.urandom(size))
    for args in (["add", name], ["commit", "-m", name, "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0


def read_file(host, name):
    handle = host.open(host.lookup(1, name))
    try:
        return host.read(handle, 0, 1 << 22)
    finally:
        host.release(handle)


def pieces_of(repo, name):
    opened = storage.open_repository(repo)
    return [opened.objects.local_path(p.digest) for p in opened.resolve("HEAD").files[name].pieces]


def test_offline_lists_what_is_missing_and_fetches_nothing(home, repo, monkeypatch):
    big(repo)
    path, = pieces_of(repo, "w.bin")
    path.chmod(0o644)
    path.unlink()
    monkeypatch.setattr(storage, "_fetch_from_registry", lambda *a: pytest.fail("offline used the network"))
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, guarantee="offline"))
    assert record["guarantee"] == "offline" and record["missing"] == 1 and record["missing_files"] == ["w.bin"]
    host = adapter.hosts[record["path"]]
    assert read_file(host, "a.txt") == b"alpha\n"
    with pytest.raises(DriverError):
        read_file(host, "w.bin")
    manager.unmount("m")
    with pytest.raises(DriverError, match="local repository") as refused:
        manager.mount({**spec(home, repo, guarantee="offline"), "repo": {"kind": "remote", "url": "http://x", "project": "p"}})
    assert refused.value.reason == "unavailable_offline"


def test_a_missing_object_of_a_local_repository_comes_from_its_registry(home, repo, monkeypatch):
    big(repo)
    path, = pieces_of(repo, "w.bin")
    content = (repo / "w.bin").read_bytes()
    path.chmod(0o644)
    path.unlink()

    def fetch(root, digest, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return True

    monkeypatch.setattr(storage, "_fetch_from_registry", fetch)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    assert "missing" not in record and "guarantee" not in record
    assert read_file(adapter.hosts[record["path"]], "w.bin") == content and path.read_bytes() == content
    manager.unmount("m")


def test_complete_holds_every_piece_before_the_mount_is_ready_or_fails(home, repo):
    big(repo)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, guarantee="complete"))
    path, = pieces_of(repo, "w.bin")
    content = path.read_bytes()
    path.chmod(0o644)
    path.unlink()  # everything is held already: the repository is not needed any more
    assert read_file(adapter.hosts[record["path"]], "w.bin") == (repo / "w.bin").read_bytes()
    cache = manager._find("m").cache
    cache.evict(0)
    assert cache.path_of(path.name if len(path.name) == 64 else path.parent.name + path.name).is_file()  # protected
    manager.unmount("m")
    assert content and not path.exists()
    with pytest.raises(DriverError, match="--guarantee complete") as failed:
        shutil.rmtree(driver_home() / "cache", ignore_errors=True)
        manager.mount(spec(home, repo, "n", guarantee="complete"))
    assert failed.value.reason == "mount_failed" and manager.count() == 0


def test_strict_verifies_on_every_open_and_takes_no_unverified_commit(home, repo, monkeypatch):
    big(repo)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, guarantee="strict"))
    host = adapter.hosts[record["path"]]
    content = (repo / "w.bin").read_bytes()
    assert read_file(host, "w.bin") == content and manager._find("m").cache.verify == "always"
    assert host.ranged is None and host.service.memory is None
    manager.unmount("m")
    resolve = storage.Repository.resolve
    monkeypatch.setattr(storage.Repository, "resolve", lambda self, ref: replace(resolve(self, ref), verified=False))
    for mode in ("strict", "complete"):
        with pytest.raises(DriverError, match="cannot be verified"):
            manager.mount(spec(home, repo, guarantee=mode))
    with pytest.raises(DriverError, match="one of"):
        manager.mount(spec(home, repo, guarantee="hopeful"))
    with pytest.raises(DriverError, match="one version"):
        manager.mount(spec(home, repo, guarantee="complete", all_versions=True))


def commit_all(repo, message, *paths):
    for args in (["add", *paths], ["commit", "-m", message, "--no-upload"]):
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 0, result.output


def test_a_difference_mount_shows_only_what_changed(home, repo):
    (repo / "same.txt").write_bytes(b"same\n")
    commit_all(repo, "two", "same.txt")
    first = storage.open_repository(repo).resolve("HEAD").commit
    (repo / "a.txt").write_bytes(b"beta\n")
    (repo / "added.txt").write_bytes(b"new\n")
    commit_all(repo, "three", "a.txt", "added.txt")
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, diff=f"{first}..HEAD"))
    host = adapter.hosts[record["path"]]
    assert record["ref"] == f"{first}..HEAD"
    listed = sorted(host.snapshot.files)
    assert listed == ["CHANGES.json", "new/a.txt", "new/added.txt", "old/a.txt"]

    def at(path):
        node = 1
        for part in path.split("/"):
            node = host.lookup(node, part)
        handle = host.open(node)
        try:
            return host.read(handle, 0, 1 << 20)
        finally:
            host.release(handle)

    assert at("old/a.txt") == b"alpha\n" and at("new/a.txt") == b"beta\n"
    changes = json.loads(at("CHANGES.json"))
    assert changes["added"] == ["added.txt"] and changes["removed"] == [] and changes["changed"] == ["a.txt"]
    assert changes["from"] == first
    manager.unmount("m")
    # A...B starts where the histories part
    record = manager.mount(spec(home, repo, diff=f"{first}...HEAD"))
    assert sorted(adapter.hosts[record["path"]].snapshot.files) == listed
    manager.unmount("m")
    for bad in ({"diff": "HEAD"}, {"diff": "a..b", "mode": "overlay"}, {"diff": "a..b", "all_versions": True}):
        with pytest.raises(DriverError):
            manager.mount(spec(home, repo, **bad))
    assert manager.count() == 0


def test_changed_tensors_are_named(tmp_path):
    from av_driver.fs import difftree as built

    def entry(pieces, kind="layers"):
        return storage.FileEntry("m", 1, "h", "", kind, tuple(storage.Piece(d, 0, 1, n) for n, d in pieces))

    old = entry([("__header__", "1"), ("w", "2"), ("b", "3")])
    new = entry([("__header__", "9"), ("w", "4"), ("c", "5")])
    assert built._parts(old, new) == {"added": ["c"], "removed": ["b"], "changed": ["w"]}
    assert built._parts(old, entry([("", "4")], "whole")) is None


def test_two_histories_without_a_common_commit():
    from av_driver.fs import difftree as built

    first = storage.Snapshot("a" * 64, "a", 0.0, {})
    second = storage.Snapshot("b" * 64, "b", 0.0, {})
    with pytest.raises(DriverError, match="no common ancestor"):
        built.common_ancestor(first, second, lambda commit: first)


def test_the_report_tells_removed_and_renamed_files_apart():
    from av_driver.fs import difftree as built

    def version(commit, **files):
        return storage.Snapshot(commit * 64, commit, 0.0, {n: storage.FileEntry(n, 1, h, "", "whole", ()) for n, h in files.items()})

    found = built.report(version("a", move="1", gone="2", same="3"), version("b", moved="1", same="3", more="4"))
    assert found["renamed"] == [{"from": "move", "to": "moved"}] and found["removed"] == ["gone"] and found["added"] == ["more"]


def test_provenance_says_verified_only_for_what_was_read(home, repo):
    big(repo)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    host = adapter.hosts[record["path"]]
    before = manager.provenance("m", "w.bin")
    assert before["schema"] == "driver-provenance-1.0" and before["commit"] == record["commit"] and not before["verified"]
    assert [p["state"] for p in before["pieces"]] == ["not read yet"] and before["pieces"][0]["verified_at"] is None
    content = read_file(host, "w.bin")
    after = manager.provenance("m", "w.bin")
    assert after["verified"] and after["pieces"][0]["verified_at"] and after["object"] and after["size"] == len(content)
    # the same through the unlisted folder
    assert ".av-provenance" not in [name for name, _i, _k in host.readdir(1)]
    folder = host.lookup(1, ".av-provenance")
    assert host.getattr(folder).kind == "dir"
    assert [name for name, _i, _k in host.readdir(folder)] == ["a.txt.json", "w.bin.json"]
    ino = host.lookup(folder, "w.bin.json")
    size = host.getattr(ino).size
    handle = host.open(ino)
    assert json.loads(host.read(handle, 0, size)) == after and host.read(handle, 1, 3) == json.dumps(after, indent=2).encode()[1:4]
    host.release(handle)
    assert host.node(host.provenance_stream(host.lookup(1, "a.txt"))).name == "a.txt.json"
    for parent, name in ((folder, "w.bin"), (folder, "nope.json"), (1, ".av-other")):
        with pytest.raises(DriverError, match="not in this version"):
            host.lookup(parent, name)
    with pytest.raises(DriverError, match="no provenance"):
        host.provenance_stream(1)
    with pytest.raises(DriverError, match="read-only"):
        host.open(ino, 1)
    with pytest.raises(DriverError):
        manager.provenance("m", "missing.bin")
    manager.unmount("m")


def test_provenance_of_an_overlay_says_what_was_changed(home, repo):
    big(repo)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, mode="overlay"))
    host = adapter.hosts[record["path"]]
    read_file(host, "w.bin")
    assert manager.provenance("m", "w.bin")["verified"]
    handle = host.open(host.lookup(1, "a.txt"), 1)
    host.write(handle, 0, b"new")
    host.release(handle)
    changed = manager.provenance("m", "a.txt")
    assert changed["changed"] and not changed["verified"] and changed["pieces"] == []
    with pytest.raises(DriverError, match="not a file"):
        host.provenance_of(1)
    manager.unmount("m", discard=True)


def test_a_nested_file_has_its_provenance_under_the_same_folders(home, repo):
    (repo / "sub").mkdir()
    (repo / "sub" / "n.txt").write_bytes(b"nested\n")
    commit_all(repo, "nested", "sub")
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    host = adapter.hosts[record["path"]]
    inner = host.lookup(host.lookup(1, ".av-provenance"), "sub")
    assert host.getattr(inner).kind == "dir" and [n for n, _i, _k in host.readdir(inner)] == ["n.txt.json"]
    assert host.getattr(host.lookup(inner, "n.txt.json")).size > 0 and manager.provenance("m", "sub/n.txt")["file"] == "sub/n.txt"
    manager.unmount("m")


def test_hundreds_of_mounts_are_bounded_by_no_limit_of_the_drivers_own(home, repo):
    """Only the limits a user sets apply (concept section 13.3): every mount is listed, serves the commit and ends."""
    adapter = FakeAdapter()
    adapter.hold = 600
    manager = MountManager(adapter, wait=30)
    records = [manager.mount(spec(home, repo, name=f"m{number}")) for number in range(200)]
    assert manager.count() == 200 and len({r["id"] for r in records}) == 200 and len({r["commit"] for r in records}) == 1
    assert {r["name"] for r in manager.listing()} == {f"m{number}" for number in range(200)}
    host = adapter.hosts[records[-1]["path"]]
    assert read_file(host, "a.txt") == b"alpha\n"
    manager.unmount_all()
    assert manager.count() == 0 and len(adapter.unmounted) == 200


def test_a_refused_refresh_names_who_holds_the_file(home, repo):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    host = adapter.hosts[record["path"]]
    handle = host.open(host.lookup(1, "a.txt"))
    host.opened_by(handle, os.getpid())
    host.opened_by(handle + 1, 0)  # a system that does not say
    assert host.open_programs() == [os.getpid()]
    # the process may have renamed itself (pytest-xdist does), so only its id is certain
    with pytest.raises(DriverError, match=rf"1 file\(s\) are open in .* by .*pid {os.getpid()}\): close them first"):
        manager.refresh(record["path"])
    host.release(handle)
    assert host.open_programs() == [] and not host.openers
    manager.unmount_all()


def test_a_process_nobody_can_name_is_given_by_its_number(monkeypatch):
    from av_driver.fs import programs

    assert programs.name_of(0x7FFFFFF0) == f"pid {0x7FFFFFF0}"
    assert str(os.getpid()) in programs.name_of(os.getpid())
    monkeypatch.setattr(programs.sys, "platform", "linux")
    assert programs.name_of(0x7FFFFFF0) == f"pid {0x7FFFFFF0}"


def test_another_av_holding_the_repository_lock_blocks_no_read_and_loses_no_change(home, repo, monkeypatch):
    holder = ("import sys\nfrom pathlib import Path\nfrom av_engine.fsutil import RepoLock\n"
              "with RepoLock(Path(sys.argv[1])):\n    print('held', flush=True)\n    sys.stdin.readline()\n")
    monkeypatch.setenv("AV_LOCK_TIMEOUT", "0.3")
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    other = subprocess.Popen([sys.executable, "-c", holder, str(repo)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        record = manager.mount(spec(home, repo, mode="overlay"))
        host = adapter.hosts[record["path"]]
        reading = host.open(host.lookup(1, "a.txt"))
        assert host.read(reading, 0, 100) == b"alpha\n"
        host.release(reading)
        handle = host.create(1, "new.txt")
        host.write(handle, 0, b"kept")
        host.release(handle)
        with pytest.raises(Exception) as caught:
            manager.commit("m", "while locked", "side", False, False)
        assert "locked" in str(caught.value)
        assert manager.diff("m")["added"] == ["new.txt"]
        other.communicate("\n", timeout=30)
        assert manager.commit("m", "after", "side", False, False)["commit"]
    finally:
        if other.poll() is None:
            other.kill()
        manager.unmount_all()


def test_hundreds_of_repositories_can_be_mounted_at_once(home, repo, tmp_path_factory):
    base = tmp_path_factory.mktemp("repos")
    adapter = FakeAdapter()
    adapter.hold = 600
    manager = MountManager(adapter, wait=30)
    for number in range(200):
        root = base / f"r{number}"
        shutil.copytree(repo, root)
        manager.mount(spec(home, root, name=f"r{number}"))
    try:
        assert manager.count() == 200 and len({r["repo"] for r in manager_mod.read_records()}) == 200
    finally:
        manager.unmount_all()


def test_a_system_wide_mount_needs_an_administrator_and_is_never_writable(home, repo, monkeypatch):
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    monkeypatch.setattr(manager_mod, "is_admin", lambda: False)
    with pytest.raises(DriverError) as caught:
        manager.mount(spec(home, repo, system=True))
    assert caught.value.reason == "access_denied" and manager.count() == 0
    monkeypatch.setattr(manager_mod, "is_admin", lambda: True)
    for extra, reason in (({"mode": "overlay"}, "validation"), ({"checkpoints": "side"}, "validation")):
        with pytest.raises(DriverError) as caught:
            manager.mount(spec(home, repo, system=True, **extra))
        assert caught.value.code == reason or caught.value.reason == reason
    adapter.name = "projfs"
    with pytest.raises(DriverError, match="other users"):
        manager.mount(spec(home, repo, system=True))
    adapter.name = "fake"
    record = manager.mount(spec(home, repo, system=True))
    assert adapter.hosts[record["path"]].shared is True
    manager.unmount("m")
    record = manager.mount(spec(home, repo))
    assert getattr(adapter.hosts[record["path"]], "shared", False) is False
    manager.unmount_all()


def test_the_command_asks_to_confirm_a_system_wide_mount(home, repo):
    result = CliRunner().invoke(cli, ["--output", "json", "fs", "mount", str(home / "x"), "--repo", str(repo), "--system"])
    assert result.exit_code != 0 and "--yes" in result.output


def test_administrator_is_asked_of_the_operating_system():
    assert manager_mod.is_admin() in (True, False)


@pytest.mark.skipif(sys.platform != "win32", reason="Dokany")
def test_dokany_shows_a_system_mount_to_every_session():
    from av_driver.fs.adapters import windows

    private = windows.mount_options(type("H", (), {})())
    shared = windows.mount_options(type("H", (), {"shared": True})())
    assert private & windows.OPT_CURRENT_SESSION and not shared & windows.OPT_CURRENT_SESSION and shared & windows.OPT_MOUNT_MANAGER


def test_records_written_at_the_same_moment_are_all_kept(home):
    threads = [threading.Thread(target=manager_mod.update_records, args=(lambda r: True, {"id": str(n), "path": str(n)}))
               for n in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(int(r["id"]) for r in manager_mod.read_records()) == list(range(40))


def test_a_file_held_open_for_a_moment_is_replaced_all_the_same(tmp_path, monkeypatch):
    from av_driver.core import files

    real, calls = os.replace, []

    def busy(source, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(source, target)

    monkeypatch.setattr(files.os, "replace", busy)
    files.atomic_write_json(tmp_path / "x.json", {"a": 1})
    assert len(calls) == 3 and json.loads((tmp_path / "x.json").read_text(encoding="utf-8")) == {"a": 1}
    calls.clear()
    with pytest.raises(PermissionError):
        files.replace_retrying("a", tmp_path / "b", attempts=1)


@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.parametrize("data", [True, False])
def test_a_mount_works_with_each_combination_of_the_optional_modules(home, repo, cache, data):
    from av_driver.core import state as state_mod

    wanted = ["fs", *(["cache"] if cache else []), *(["data"] if data else [])]
    state_mod.enable(wanted)
    for name, on in (("cache", cache), ("data", data)):
        if not on:
            state_mod.disable([name])
    assert {m for m in state_mod.load()["modules"] if m in ("cache", "data")} == {m for m in wanted if m != "fs"}
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    host = adapter.hosts[record["path"]]
    opened = host.open(host.lookup(1, "a.txt"))
    assert host.read(opened, 0, 100) == b"alpha\n"
    areas = driver_home() / "tmp"
    assert (areas.is_dir() and any(areas.iterdir())) is (not cache)
    manager.unmount("m")
    assert not areas.is_dir() or list(areas.iterdir()) == []


def test_a_close_still_on_its_way_is_waited_for(monkeypatch):
    from av_driver.fs import manager

    counts = [1, 1, 0]
    assert manager._still_open(types.SimpleNamespace(open_count=lambda: counts.pop(0))) == 0 and not counts
    monkeypatch.setattr(manager, "CLOSE_LAG", 0.05)
    assert manager._still_open(types.SimpleNamespace(open_count=lambda: 2)) == 2

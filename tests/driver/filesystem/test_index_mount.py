"""A second mount of a version comes from its index: the same files, and the commit whenever the index will not do."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver.cache.store import Cache
from av_driver.core import nativecore
from av_driver.core import state as state_mod
from av_driver.core.files import driver_home
from av_driver.fs import indexcache, mountindex, nativehost
from av_driver.fs import manager as manager_mod
from av_driver.fs.host import MountHost
from av_driver.fs.manager import MountManager
from av_driver.fs.tree import Tree
from av_sdk import storage

from tests.driver.filesystem.test_manager import FakeAdapter, spec


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)  # these tests are about the compiled core


@pytest.fixture
def repo(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    (repo / "sub").mkdir()
    (repo / "a.txt").write_bytes(b"alpha\n")
    (repo / "sub" / "b.bin").write_bytes(b"beta" * 10)
    for args in (["add", "a.txt", "sub/b.bin"], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return repo


@pytest.fixture
def points(tmp_path_factory):
    """Where to mount: outside the repository."""
    return tmp_path_factory.mktemp("points")


class Mounts:
    def __init__(self, home, repo, **adapter):
        self.home, self.repo = home, repo
        self.adapter = FakeAdapter()
        for name, value in adapter.items():
            setattr(self.adapter, name, value)
        self.manager = MountManager(self.adapter, wait=5)

    def mount(self, **extra):
        """(host, content of every file) of one mount, taken down again."""
        record = self.manager.mount(spec(self.home, self.repo, **extra))
        host = self.adapter.hosts[record["path"]]
        found = {}
        for path in ("a.txt", "sub/b.bin"):
            ino = 1
            for part in path.split("/"):
                ino = host.lookup(ino, part)
            handle = host.open(ino)
            found[path] = host.read(handle, 0, 100)
            host.release(handle)
        assert [name for name, _ino, _kind in host.readdir(1)][:2] == ["a.txt", "sub"]
        assert host.total_size() == 46 and host.entry_count() == 4
        self.manager.unmount(record["id"])
        return host, found


def from_index(host) -> bool:
    return isinstance(host.snapshot.files, mountindex.IndexFiles)  # not read from the commit


def stats() -> dict:
    cache = Cache(driver_home() / "cache", budget_bytes=1 << 40)
    try:
        pins = cache._db.execute("select name from pins").fetchall()
        return {**cache.stats(), "pin_names": [name for (name,) in pins]}
    finally:
        cache.close()


def test_the_second_mount_reads_the_index_and_shows_the_same(points, repo):
    mounts = Mounts(points, repo)
    first, before = mounts.mount()
    assert not from_index(first) and stats()["mount_indexes"] == 1
    second, after = mounts.mount()
    assert from_index(second) and before == after == {"a.txt": b"alpha\n", "sub/b.bin": b"beta" * 10}
    assert second.snapshot.commit == first.snapshot.commit and second.snapshot.requested == "HEAD"
    assert dict(second.snapshot.files) == dict(first.snapshot.files)
    assert stats()["pin_names"] == []  # nothing stays pinned after the unmount


def test_the_index_is_pinned_only_while_mounted(points, repo):
    mounts = Mounts(points, repo)
    mounts.mount()
    record = mounts.manager.mount(spec(mounts.home, repo))
    assert stats()["pin_names"] == [f"index-{record['id']}"]
    mounts.manager.unmount(record["id"])
    assert stats()["pin_names"] == []


def index_file() -> object:
    with sqlite3.connect(driver_home() / "cache" / "index.sqlite") as db:
        digest = db.execute("select digest from mount_indexes").fetchone()[0]
    return driver_home() / "cache" / "objects" / digest[:2] / digest[2:]


def test_a_damaged_index_is_built_again_from_the_commit(points, repo):
    mounts = Mounts(points, repo)
    mounts.mount()
    target = index_file()
    target.chmod(0o600)
    target.write_bytes(b"not an index")
    host, found = mounts.mount()
    assert not from_index(host) and found["a.txt"] == b"alpha\n"
    again, _found = mounts.mount()
    assert from_index(again)


def test_content_other_than_what_was_saved_is_refused(points, repo, caplog):
    mounts = Mounts(points, repo)
    mounts.mount()
    with sqlite3.connect(driver_home() / "cache" / "index.sqlite") as db:
        db.execute("update mount_indexes set payload=?", ("0" * 64,))
    with caplog.at_level(logging.WARNING, logger="av_driver"):
        host, _found = mounts.mount()
    assert not from_index(host) and "not the content that was saved" in caplog.text


def test_strict_mounts_and_systems_that_must_rename_read_the_commit(points, repo):
    mounts = Mounts(points, repo)
    mounts.mount()
    assert not from_index(mounts.mount(guarantee="strict")[0])
    windows = Mounts(points, repo, naming="windows")
    assert not from_index(windows.mount()[0])  # saved for posix names only
    assert from_index(windows.mount()[0])


def test_a_commit_that_is_gone_is_not_mounted_from_its_index(points, repo):
    mounts = Mounts(points, repo)
    first, _found = mounts.mount()
    commit = first.snapshot.commit
    opened = storage.open_repository(repo)
    assert opened.commit_of("HEAD") == commit and opened.has_commit(commit) and not opened.has_commit("0" * 64)
    for path in (repo / ".av" / "commits").glob(f"{commit}*"):
        path.unlink()
    with pytest.raises(Exception, match="unknown revision"):
        mounts.manager.mount(spec(points, repo))


def test_without_the_cache_module_nothing_is_kept(points, repo, monkeypatch):
    modules = dict(state_mod.load(), modules=["core", "io", "security", "filesystem"])
    monkeypatch.setattr(state_mod, "load", lambda: modules)
    mounts = Mounts(points, repo)
    assert not from_index(mounts.mount()[0]) and not from_index(mounts.mount()[0])
    assert not (driver_home() / "cache" / "index.sqlite").exists()


def test_a_failure_while_saving_or_looking_stops_no_mount(points, repo, monkeypatch, caplog):
    mounts = Mounts(points, repo)

    def refuse(*_args, **_options):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patched, caplog.at_level(logging.WARNING, logger="av_driver"):
        patched.setattr(Cache, "save_index", refuse)
        mounts.mount()
        patched.setattr(Cache, "index_of", refuse)
        assert not from_index(mounts.mount()[0])
    assert "no mount index" in caplog.text and "is built again" in caplog.text
    assert stats()["mount_indexes"] == 0


def test_a_snapshot_the_format_cannot_hold_is_left_alone(driver_home, caplog):
    shot = storage.Snapshot("c" * 64, "main", 0.0, {"a": storage.FileEntry("a", 1, "not a digest", "file", "whole", ())})
    cache = Cache(driver_home / "cache", budget_bytes=1 << 30)
    with caplog.at_level(logging.WARNING, logger="av_driver"):
        indexcache.save(cache, shot, Tree.from_snapshot(shot), "me", "posix")
    assert "no mount index" in caplog.text and cache.stats()["mount_indexes"] == 0
    assert cache.index_of("c" * 64, "me") is None
    cache.close()


def test_another_reader_needs_its_own_index(driver_home):
    shot = storage.Snapshot("c" * 64, "main", 0.0, {"a": storage.FileEntry("a", 1, "a" * 64, "file", "whole", ())})
    cache = Cache(driver_home / "cache", budget_bytes=1 << 30)
    indexcache.save(cache, shot, Tree.from_snapshot(shot), "mine", "posix")
    assert indexcache.load("c" * 64, "mine", "main", "posix") is not None
    assert indexcache.load("c" * 64, "theirs", "main", "posix") is None
    cache.close()


def test_the_index_listing_gives_entries_without_searching(driver_home):
    files = {f"d/{n:02d}": storage.FileEntry(f"d/{n:02d}", n, "a" * 64, "file", "whole", ()) for n in range(12)}
    shot = storage.Snapshot("c" * 64, "main", 0.0, files)
    data = mountindex.build(shot, Tree.from_snapshot(shot), clean=("posix",))
    opened = mountindex.MountIndex(data, "c" * 64).snapshot("main").files
    assert list(opened.values()) == list(files.values()) and list(opened.items()) == list(files.items())
    assert len(opened.values()) == len(opened.items()) == 12


@pytest.mark.skipif(nativecore.built() is None, reason="the compiled core was not built here")
def test_a_small_version_gets_the_compiled_host_at_once(points, repo, monkeypatch):
    mounts = Mounts(points, repo)
    first, before = mounts.mount()
    assert isinstance(first, nativehost.NativeHost) and not from_index(first)
    second, after = mounts.mount()
    assert isinstance(second, nativehost.NativeHost) and from_index(second) and before == after


@pytest.mark.skipif(nativecore.built() is None, reason="the compiled core was not built here")
def test_a_large_version_or_the_python_core_gets_it_later_or_not_at_all(points, repo, monkeypatch):
    mounts = Mounts(points, repo)
    monkeypatch.setattr(nativehost, "SMALL", 1)  # two files: over the limit
    assert type(mounts.mount()[0]) is MountHost
    assert isinstance(mounts.mount()[0], nativehost.NativeHost)  # from the saved index
    monkeypatch.setenv(nativecore.VARIABLE, "python")
    host, _ = mounts.mount()
    assert type(host) is MountHost and from_index(host)


def test_what_the_index_cannot_hold_gets_the_python_host(points, repo, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise ValueError("not a digest the index can hold")

    monkeypatch.setattr(mountindex, "build", refuse)
    host, _ = Mounts(points, repo).mount()
    assert type(host) is MountHost


def test_the_writer_lets_the_mount_answer_first_and_hurries_when_it_is_taken_down(monkeypatch):
    saved, leaving = [], threading.Event()
    # mounts that earlier tests left behind write through this too: only this call is looked at
    monkeypatch.setattr(manager_mod.indexcache, "save", lambda *index: saved.append(index) if index == ("what",) else None)
    monkeypatch.setattr(manager_mod, "INDEX_AFTER", 60)
    writer = threading.Thread(target=manager_mod._index_later, args=(leaving, "what"))
    writer.start()
    time.sleep(0.05)
    assert saved == []
    leaving.set()
    writer.join(10)
    assert saved == [("what",)]

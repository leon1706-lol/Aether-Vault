"""Write-back against a real registry app: files written to the folder become commits and reach it by themselves."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
from __future__ import annotations

import os
import shutil
import threading
import time

import pytest
import requests
from click.testing import CliRunner

from av_driver.errors import DriverError
from av_driver.fs import writeback
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.fs.overlay import Overlay
from av_driver.io.engine import Engine
from av_sdk import storage
from python.av_cli.main import cli
from test_server import client, db  # noqa: F401,F811


class Registry:
    """The registry app behind `requests`, with a switch to unplug it."""

    def __init__(self, app, monkeypatch) -> None:
        self.app, self.up = app, True

        def request(session, method, url, params=None, data=None, headers=None, json=None, files=None, **_):
            if not self.up:
                raise requests.ConnectionError("unplugged")
            if data is not None and not isinstance(data, (bytes, str, dict)):
                data = data.read() if hasattr(data, "read") else b"".join(data)
            found = app.request(method, "/" + url.split("/", 3)[3], params=params, content=data, headers=headers, json=json,
                                files=files)
            return Answer(found)

        monkeypatch.setattr(requests.Session, "request", request)


class Answer:
    def __init__(self, found):
        self.found, self.status_code, self.headers, self.content, self.text = (found, found.status_code, found.headers,
                                                                              found.content, found.text)

    def json(self):
        return self.found.json()

    def raise_for_status(self):
        self.found.raise_for_status()

    def iter_content(self, chunk_size=1):
        yield self.content

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def av(*args: str) -> str:
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result.output


@pytest.fixture
def world(db, repo, monkeypatch, tmp_path):
    """A repository with a pushed branch `work`, checked out nowhere, and the registry behind it."""
    pytest.importorskip("aether_core")
    registry = Registry(db, monkeypatch)
    (repo / "a.txt").write_text("alpha")
    (repo / "b.txt").write_text("beta")
    av("add", ".")
    av("commit", "-m", "start")
    av("branch", "work")
    repository = storage.open_repository(repo)
    return registry, repository, repo


@pytest.fixture
def mounted(world, tmp_path):
    """An overlay as the mount makes it, with its writer; no filesystem driver needed."""
    _registry, _repository, repo = world
    opened = []

    def make(branch: str = "work", folder: str = "up", **more):
        repository = storage.open_repository(repo)
        cache = Cache(tmp_path / f"cache-{folder}-{len(opened)}", budget_bytes=1 << 30)
        engine = Engine(repository.objects, cache.partial_dir(), workers=2, inflight_bytes=1 << 26)
        service = ObjectService(cache, engine, "test", MemoryCache(1 << 20))
        overlay = Overlay(repository.resolve(branch), service, tmp_path / folder, adopt=True)
        opened.append((engine, cache))
        more.setdefault("settle", 0.0)
        return overlay, writeback.Writer(overlay, str(repo), branch, name="data", **more)

    yield make
    for engine, cache in opened:
        engine.close()
        cache.close()


def put(overlay, name: str, data: bytes, keep_open: bool = False) -> int:
    if overlay._kind(name) is None:
        handle = overlay.create(1, name)
    else:
        handle = overlay.open(overlay.lookup(1, name), os.O_RDWR | os.O_TRUNC)
    overlay.write(handle, 0, data)
    if not keep_open:
        overlay.release(handle)
    return handle


def on_registry(registry, repository, branch: str) -> dict[str, int]:
    """path -> size of what the registry's branch holds."""
    tip = registry.app.get(f"/api/refs/{repository.project_id}/{branch}").json()["commit_hash"]
    return {p: e.size for p, e in repository.resolve(tip).files.items()}


def test_writes_deletions_and_renames_reach_the_registry(world, mounted):
    registry, repository, _repo = world
    overlay, writer = mounted()
    assert writer.run_once() is None
    put(overlay, "new.txt", b"hello")
    open_handle = put(overlay, "still.txt", b"not yet", keep_open=True)
    put(overlay, "scratch.tmp", b"temporary")
    put(overlay, ".env", b"kept too")
    assert writer.run_once()
    assert on_registry(registry, repository, "work") == {"a.txt": 5, "b.txt": 4, "new.txt": 5, ".env": 8}
    assert writer.status()["local"] == ["scratch.tmp", "still.txt"] and writer.status()["unsent_commits"] == 0
    overlay.release(open_handle)
    overlay.unlink(1, "a.txt")
    overlay.rename(1, "b.txt", 1, "c.txt")
    overlay.rename(1, "scratch.tmp", 1, "kept.bin")
    assert writer.run_once(final=True)
    assert on_registry(registry, repository, "work") == {"new.txt": 5, "still.txt": 7, ".env": 8, "c.txt": 4, "kept.bin": 9}
    assert writer.status()["local"] == [] and overlay.diff() == {"added": [], "modified": [], "removed": []}


def test_offline_changes_wait_and_are_sent_later(world, mounted):
    registry, repository, _repo = world
    overlay, writer = mounted()
    registry.up = False
    put(overlay, "off.txt", b"offline")
    assert writer.run_once()
    status = writer.status()
    assert not status["online"] and status["unsent_commits"] == 1 and status["unsent_bytes"] == 7
    registry.up = True
    writer.run_once()
    assert writer.status()["unsent_commits"] == 0 and on_registry(registry, repository, "work")["off.txt"] == 7


def clone(world, tmp_path, name: str = "theirs"):
    """Another machine's copy of the repository as it is now."""
    repo = world[2]
    shutil.copytree(repo, tmp_path / name)
    return storage.open_repository(tmp_path / name)


def commit_there(registry, other, tmp_path, name: str, data: bytes) -> None:
    source = tmp_path / f"source-{name}"
    source.write_bytes(data)
    base = other.follow("work").local
    made = storage.commit_changes(other, base, "work", {name: source}, f"theirs: {name}", push=True).commit
    assert registry.app.get(f"/api/refs/{other.project_id}/work").json()["commit_hash"] == made


def test_others_changes_to_other_files_are_kept(world, mounted, tmp_path):
    registry, repository, _repo = world
    overlay, writer = mounted()
    put(overlay, "mine.txt", b"mine")
    assert writer.run_once()
    other = clone(world, tmp_path)
    commit_there(registry, other, tmp_path, "theirs.txt", b"theirs!")
    put(overlay, "more.txt", b"more")
    assert writer.run_once()
    assert set(on_registry(registry, repository, "work")) == {"a.txt", "b.txt", "mine.txt", "theirs.txt", "more.txt"}
    assert writer.status()["conflicts"] == [] and overlay.lookup(1, "theirs.txt")
    commit_there(registry, other, tmp_path, "later.txt", b"later")
    writer.run_once()  # nothing of ours waits: the view just follows
    assert overlay.lookup(1, "later.txt")


def test_the_same_file_changed_on_both_sides_keeps_both(world, mounted, tmp_path):
    registry, repository, _repo = world
    overlay, writer = mounted()
    other = clone(world, tmp_path)
    commit_there(registry, other, tmp_path, "a.txt", b"their alpha")
    put(overlay, "a.txt", b"my alpha, longer")
    assert writer.run_once()
    status = writer.status()

    (conflict,) = status["conflicts"]
    assert status["branch"] == conflict["kept_on"] and status["branch"].startswith("writeback-data-") and status["wanted"] == "work"
    assert on_registry(registry, repository, "work")["a.txt"] == 11
    assert on_registry(registry, repository, status["branch"])["a.txt"] == 16
    put(overlay, "z.txt", b"z")
    assert writer.run_once() and on_registry(registry, repository, status["branch"])["z.txt"] == 1


@pytest.mark.parametrize("same_file", [False, True])
def test_commits_made_offline_meet_a_moved_branch(world, mounted, tmp_path, same_file):
    registry, repository, _repo = world
    overlay, writer = mounted()
    other = clone(world, tmp_path)
    registry.up = False
    put(overlay, "a.txt" if same_file else "off.txt", b"made offline")
    assert writer.run_once()
    put(overlay, "off2.txt", b"2")
    assert writer.run_once()
    registry.up = True
    commit_there(registry, other, tmp_path, "a.txt" if same_file else "theirs.txt", b"theirs")
    writer.run_once()
    writer.run_once()
    status = writer.status()
    assert status["unsent_commits"] == 0, status
    if same_file:
        assert status["branch"].startswith("writeback-") and on_registry(registry, repository, "work")["a.txt"] == 6
        kept = on_registry(registry, repository, status["branch"])
        assert kept["a.txt"] == 12 and kept["off2.txt"] == 1
    else:
        assert status["branch"] == "work"
        assert set(on_registry(registry, repository, "work")) == {"a.txt", "b.txt", "off.txt", "off2.txt", "theirs.txt"}


def test_sync_returns_only_when_the_registry_has_it(world, mounted):
    registry, repository, _repo = world
    overlay, writer = mounted(sync=True, settle=60.0)
    handle = put(overlay, "s.txt", b"synced", keep_open=True)
    overlay.fsync(handle)
    assert on_registry(registry, repository, "work")["s.txt"] == 6
    overlay.write(handle, 6, b"+more")  # the open file keeps being the folder's file
    overlay.release(handle)
    assert writer.run_once(final=True) and on_registry(registry, repository, "work")["s.txt"] == 11
    registry.up = False
    handle = put(overlay, "t.txt", b"t", keep_open=True)
    with pytest.raises(DriverError, match="doesn't have"):
        overlay.fsync(handle)
    overlay.release(handle)


def test_unchanged_content_makes_no_commit(world, mounted):
    _registry, repository, _repo = world
    overlay, writer = mounted()
    before = repository.branches()["work"]
    put(overlay, "a.txt", b"alpha")
    assert writer.run_once() is None and writer.status()["local"] == [] and repository.branches()["work"] == before


def test_writes_wait_while_too_much_is_unsent(world, mounted):
    registry, _repository, _repo = world
    overlay, writer = mounted(limit=8)
    registry.up = False
    put(overlay, "one.bin", b"123456789012")  # nothing was waiting: one file of any size goes through
    writer.run_once()
    handle = overlay.create(1, "two.bin")
    done = threading.Event()

    def write() -> None:
        overlay.write(handle, 0, b"more")
        done.set()

    thread = threading.Thread(target=write, daemon=True)
    thread.start()
    assert not done.wait(0.5)
    registry.up = True
    writer.run_once()
    assert done.wait(10)
    overlay.release(handle)
    registry.up = False
    writer.run_once()
    waiting = threading.Thread(target=lambda: pytest.raises(DriverError, overlay.write, overlay.create(1, "three"), 0, b"x" * 9))
    waiting.start()
    time.sleep(0.4)
    writer.stop(final=False)
    waiting.join(10)
    assert not waiting.is_alive()


def test_a_frozen_project_and_the_running_thread(world, mounted, monkeypatch):
    registry, repository, _repo = world
    overlay, writer = mounted()
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (True, "audit"))
    put(overlay, "f.txt", b"f")
    assert writer.run_once() is None and "frozen" in writer.status()["last_error"]
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (False, ""))
    writer.start(every=0.05)
    for _ in range(100):
        if writer.status()["commits"]:
            break
        time.sleep(0.05)
    writer.stop()
    assert on_registry(registry, repository, "work")["f.txt"] == 1


def test_a_branch_with_a_slash_keeps_its_name_on_the_registry(world, tmp_path):
    registry, repository, _repo = world
    source = tmp_path / "s"
    source.write_bytes(b"overlay")
    base = repository.branches()["work"]
    made = storage.commit_changes(repository, base, "overlay-data", {"s.txt": source}, "from an overlay", push=True).commit
    assert registry.app.get(f"/api/refs/{repository.project_id}/overlay-data").json()["commit_hash"] == made
    assert registry.app.get(f"/api/refs/{repository.project_id}/data").status_code == 404


class NoFilesystem:
    name, limits, writable = "none", (), True


def test_what_a_write_back_mount_refuses(world, tmp_path_factory, monkeypatch):
    registry, repository, repo = world
    manager = MountManager(adapter=NoFilesystem())
    point = tmp_path_factory.mktemp("point")
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "mode": "writeback", "ref": "work"}

    def refused(match: str, **changes) -> None:
        with pytest.raises(DriverError, match=match):
            manager.mount({**spec, **changes})

    refused("--ref with a branch", ref="")
    refused("--ref with a branch", ref="nothing")
    refused("checked out", ref="main")
    refused("offline", guarantee="offline")
    refused("shows one branch", all_versions=True)
    refused("--sync belongs", mode="overlay", sync=True)
    av("branch", "other")
    av("checkout", "other")
    refused("needs --allow-protected", ref="main")
    monkeypatch.setattr(storage.Repository, "driver_policy", lambda self: {"modes": ["read-only"]})
    refused("do not allow write-back")
    monkeypatch.setattr(storage.Repository, "driver_policy", lambda self: {"modes": ["writeback"]})
    refused("do not allow write-back to 'main'", ref="main", allow_protected=True)

    def unreachable(self):
        raise storage.StorageError("unreachable_queued", "no")

    monkeypatch.setattr(storage.Repository, "driver_policy", unreachable)
    refused("cannot be asked", ref="main", allow_protected=True)
    monkeypatch.setattr(storage.Repository, "driver_policy", lambda self: {})
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (True, "audit"))
    refused("frozen")


@pytest.mark.skipif(default_adapter(None) is None or not getattr(default_adapter(None), "writable", True),
                    reason="needs a writable filesystem driver")
def test_a_real_write_back_folder(world, tmp_path_factory):
    registry, repository, repo = world
    point = tmp_path_factory.mktemp("folder")
    manager = MountManager(wait=30)
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "mode": "writeback", "ref": "work",
            "name": "wb", "settle": 0.3}
    manager.mount(spec)
    try:
        (point / "from-a-program.bin").write_bytes(os.urandom(200_000))
        end = time.time() + 40
        while time.time() < end and not manager.listing()[0]["writeback_status"]["commits"]:
            time.sleep(0.1)
        status = manager.listing()[0]["writeback_status"]
        assert status["commits"] and status["last_error"] is None and status["unsent_commits"] == 0, status
        assert on_registry(registry, repository, "work")["from-a-program.bin"] == 200_000
        os.remove(point / "b.txt")
        os.replace(point / "a.txt", point / "renamed.txt")
        synced = manager.sync("wb")
        assert synced["local"] == [] and synced["unsent_commits"] == 0, synced
        assert set(on_registry(registry, repository, "work")) == {"from-a-program.bin", "renamed.txt"}
        assert (point / "renamed.txt").read_bytes() == b"alpha"
        registry.up = False
        (point / "later.txt").write_bytes(b"later")
        left = manager.unmount("wb")
    finally:
        manager.unmount_all()
    assert left["not_sent"]["unsent_commits"] == 1 and left["not_sent"]["local"] == [], left
    registry.up = True
    manager.mount(spec)  # what waited goes first
    try:
        end = time.time() + 40
        while time.time() < end and repository.queued():
            time.sleep(0.1)
        assert on_registry(registry, repository, "work")["later.txt"] == 5
    finally:
        assert "not_sent" not in manager.unmount("wb")

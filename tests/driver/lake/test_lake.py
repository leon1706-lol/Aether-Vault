"""Data folders over a local folder source, and the source clients themselves."""
from __future__ import annotations

import os
import time
from types import SimpleNamespace
from pathlib import Path

import pytest

from av_driver.fs.adapters import default_adapter
from av_driver.lake.listing import ListingTree
from av_driver import api
from av_driver.core import state as state_mod
from av_driver.errors import DriverError
from av_sdk import storage

lake = storage.data_sources()


@pytest.fixture
def data(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("source")
    (root / "a.txt").write_bytes(b"alpha")
    (root / "sub").mkdir()
    (root / "sub" / "big.bin").write_bytes(os.urandom(9 * 1024 * 1024))
    return root


@pytest.fixture
def mounts(tmp_path_factory):
    if not any(api.filesystem_drivers().values()):
        pytest.skip("no filesystem driver on this computer")
    state_mod.enable(["fs", "cache", "lake", "writeback"])
    made: list[str] = []
    base = tmp_path_factory.mktemp("points")

    def mount(source: Path, name: str, **options):
        point = base / name
        point.mkdir(exist_ok=True)
        record = api.mount(str(point), source=str(source), **options)
        made.append(record["id"])
        return point, record

    yield mount
    for key in [m["id"] for m in api.mounts()]:
        api.unmount(key, discard=True)
    api.stop()


def wait_for(check, seconds: float = 20.0):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError("did not happen in time")


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_a_folder_source_reads_the_listed_version_only(data, mounts):
    point, record = mounts(data, "ro")
    assert record["commit"] == "" and record["note"] == "source data, not versioned"
    assert (point / "a.txt").read_bytes() == b"alpha"
    assert (point / "sub" / "big.bin").read_bytes() == (data / "sub" / "big.bin").read_bytes()
    with pytest.raises(OSError):
        (point / "a.txt").write_bytes(b"no")

    (data / "a.txt").write_bytes(b"other content")
    (data / "new.txt").write_bytes(b"new")
    # a cached file stays the listed one; the new one is not listed
    assert (point / "a.txt").read_bytes() == b"alpha" and not (point / "new.txt").exists()
    api.refresh(record["id"])
    assert (point / "a.txt").read_bytes() == b"other content" and (point / "new.txt").read_bytes() == b"new"
    if hasattr(os, "statvfs"):  # what `df` asks
        assert os.statvfs(point).f_files >= 4
    proof = api.provenance(str(point / "a.txt"))
    assert proof["note"] == "source data, not versioned" and len(proof["sha256"]) == 64


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_a_changed_source_file_is_refused_not_mixed(data, mounts):
    point, _record = mounts(data, "ro")
    (data / "sub" / "big.bin").write_bytes(os.urandom(9 * 1024 * 1024))
    with pytest.raises(OSError):
        (point / "sub" / "big.bin").read_bytes()


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_offline_shows_what_is_here_and_complete_fetches_all(data, mounts):
    point, record = mounts(data, "all", guarantee="complete")
    api.unmount(record["id"])
    (data / "a.txt").unlink()
    again, record = mounts(data, "all", guarantee="offline")
    assert not record.get("missing")
    assert (again / "a.txt").read_bytes() == b"alpha"


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_writeback_uploads_renames_and_keeps_both_sides_of_a_conflict(data, mounts):
    point, record = mounts(data, "wb", mode="writeback", settle=0.2)
    (point / "made.txt").write_bytes(b"made here")
    wait_for(lambda: (data / "made.txt").is_file())
    assert (data / "made.txt").read_bytes() == b"made here"
    os.rename(point / "a.txt", point / "renamed.txt")
    wait_for(lambda: (data / "renamed.txt").is_file() and not (data / "a.txt").exists())

    (data / "made.txt").write_bytes(b"theirs, changed meanwhile")
    (point / "made.txt").write_bytes(b"ours")
    left = api.sync(record["id"])
    wait_for(lambda: api.sync(record["id"])["local"] == [])
    assert (data / "made.txt").read_bytes() == b"theirs, changed meanwhile"
    copies = list(data.glob("made.conflict-*.txt"))
    assert len(copies) == 1 and copies[0].read_bytes() == b"ours"
    assert left["uploaded"] >= 2
    wait_for(lambda: (point / "made.txt").read_bytes() == b"theirs, changed meanwhile")


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_adopt_makes_one_commit_of_the_folder(data, mounts, tmp_path_factory):
    from click.testing import CliRunner

    from av_cli.main import cli

    repo = tmp_path_factory.mktemp("adopting")
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(repo)
        assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    point, record = mounts(data, "adopt", mode="overlay")
    (point / "extra.txt").write_bytes(b"added in the folder")
    found = api.adopt(record["id"], str(repo), "from the source")
    files = storage.open_repository(str(repo)).resolve(found["commit"]).files
    assert sorted(files) == ["a.txt", "extra.txt", "sub/big.bin"] and found["branch"].startswith("adopt-")
    assert not (data / "extra.txt").exists()


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_refusals(data, mounts, tmp_path_factory):
    with pytest.raises(DriverError) as caught:
        mounts(data, "ro", guarantee="strict")
    assert caught.value.reason == "validation"
    with pytest.raises(DriverError) as caught:
        mounts(data, "ro", guarantee="offline")
    assert caught.value.reason == "unavailable_offline"


def test_the_folder_client_writes_on_condition(tmp_path):
    root = tmp_path / "s"
    root.mkdir()
    source = lake.open_source(str(root))
    local = tmp_path / "in"
    local.write_bytes(b"one")
    version = source.put("d/x", local, None)
    with pytest.raises(lake.SourceError) as caught:
        source.put("d/x", local, None)
    assert caught.value.reason == "conflict"
    assert [e.path for e in source.entries()] == ["d/x"] and source.read("d/x", version, 1, 2) == b"ne"
    with pytest.raises(lake.SourceError):
        source.read("d/x", "old", 0, 1)
    with pytest.raises(lake.SourceError):
        source.read("../x", version, 0, 1)
    with pytest.raises(lake.SourceError):
        source.delete("d/x", "old")
    source.delete("d/x", version)
    assert source.stat("d/x") is None
    source.delete("d/x", version)


def test_internal_addresses_and_plain_http_credentials_are_refused():
    with pytest.raises(lake.SourceError) as caught:
        lake.open_source("http://127.0.0.1:9/x/")
    assert caught.value.reason == "private_address"
    with pytest.raises(lake.SourceError) as caught:
        lake.open_source("http://93.184.216.34/x/", env={"AV_SOURCE_AUTHORIZATION": "Bearer t"})
    assert caught.value.reason == "invalid"
    for bad in ("ftp://x/y", "http://user:pw@example.com/", "s3:///x"):
        with pytest.raises(lake.SourceError):
            lake.open_source(bad, env={})


def test_a_listing_knows_how_many_entries_it_has(tmp_path):
    tree = ListingTree(tmp_path / "listing.sqlite", 0.0)
    try:
        tree.fill([SimpleNamespace(path="sub/a.txt", size=1, version="v")], fold_case=False)
        assert len(tree) == 3  # the root, the folder and the file
    finally:
        tree.close()


def test_a_million_entries_are_listed_from_disk(tmp_path):
    """The listing lives in SQLite and is read in pages, so a huge folder costs disk, not memory."""
    tree = ListingTree(tmp_path / "listing.sqlite", 0.0)
    try:
        tree.fill((SimpleNamespace(path=f"d{n // 1_000_000}/f{n:07}", size=1, version="v") for n in range(1_000_000)), fold_case=False)
        assert len(tree) == 1_000_002
        folder = tree.lookup(1, "d0")
        assert tree.node(tree.lookup(folder, "f0999999")).size == 1
    finally:
        tree.close()


def test_a_system_wide_data_folder_is_shown_to_every_user(data, tmp_path_factory, monkeypatch):
    from av_driver.fs import manager as manager_mod
    from av_driver.fs.manager import MountManager
    from tests.driver.filesystem.test_manager import FakeAdapter

    state_mod.enable(["fs", "cache", "lake"])
    monkeypatch.setattr(manager_mod, "is_admin", lambda: True)
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    for name, system in (("everyone", True), ("mine", False)):
        point = tmp_path_factory.mktemp(name)
        record = manager.mount({"path": str(point), "source": str(data), "name": name, "system": system})
        assert getattr(adapter.hosts[record["path"]], "shared", False) is system
    manager.unmount_all()


@pytest.mark.parametrize("path", ["..\\..\\x", "C:/x", "sub/a?.txt", "sub/nul"])
def test_a_windows_mount_refuses_a_name_it_could_not_open(tmp_path, path):
    tree = ListingTree(tmp_path / "listing.sqlite", 0.0)
    try:
        with pytest.raises(DriverError, match="cannot show"):
            tree.fill([SimpleNamespace(path=path, size=1, version="v")], fold_case=True)
        tree.fill([SimpleNamespace(path=path, size=1, version="v")], fold_case=False)  # fine where the system allows it
    finally:
        tree.close()

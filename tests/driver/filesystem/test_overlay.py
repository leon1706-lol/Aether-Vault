"""The writable overlay: namespace operations, copy-up, the journal across a restart, difference, discard."""
from __future__ import annotations

import os

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs.overlay import Overlay
from av_driver.fs.tree import DIR, ROOT
from av_driver.io.engine import Engine
from av_driver.rules import mountstate
from av_sdk.storage import Snapshot
from tests.driver.filesystem.test_host import entry
from tests.driver.io.faultsource import FaultySource

W, TRUNC = 0o2, 0o1000


@pytest.fixture
def env(tmp_path):
    source = FaultySource()
    files = {
        "README.md": entry("README.md", source, b"hello world\n"),
        "models/a.bin": entry("models/a.bin", source, b"A" * 1500, b"B" * 1000),
        "models/deep/b.txt": entry("models/deep/b.txt", source, b"bee"),
    }
    snap = Snapshot("c" * 64, "main", 1_700_000_000.0, files)
    cache = Cache(tmp_path / "cache", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "local:t", MemoryCache(1 << 20))
    made = []

    def make(**kw):
        host = Overlay(snap, service, tmp_path / "ov", **kw)
        made.append(host)
        return host

    yield make, snap, tmp_path
    engine.close()
    cache.close()


def names_of(host, ino=ROOT):
    return [n for n, _i, _k in host.readdir(ino)]


def read_all(host, path):
    ino = ROOT
    for part in path.split("/"):
        ino = host.lookup(ino, part)
    handle = host.open(ino)
    data = host.read(handle, 0, 1 << 20)
    host.release(handle)
    return data


def test_a_fresh_overlay_shows_the_base_and_has_no_changes(env):
    make, snap, _ = env
    host = make()
    assert names_of(host) == ["README.md", "models"] and not host.dirty() and host.diff() == {"added": [], "modified": [], "removed": []}
    assert read_all(host, "models/a.bin") == b"A" * 1500 + b"B" * 1000
    stat = host.getattr(host.lookup(ROOT, "README.md"))
    assert (stat.size, stat.mode, stat.mtime) == (12, 0o644, 1_700_000_000.0)
    assert host.getattr(ROOT).kind == DIR


def test_create_write_read_back_and_diff(env):
    make, _, _ = env
    host = make()
    handle = host.create(ROOT, "new.txt")
    assert host.write(handle, 0, b"fresh") == 5 and host.write(handle, 5, b"!!") == 2
    host.fsync(handle)
    assert host.read(handle, 0, 100) == b"fresh!!"
    host.release(handle)
    assert read_all(host, "new.txt") == b"fresh!!" and host.getattr(host.lookup(ROOT, "new.txt")).size == 7
    assert host.diff() == {"added": ["new.txt"], "modified": [], "removed": []} and host.dirty()
    with pytest.raises(DriverError):
        host.create(ROOT, "new.txt")
    with pytest.raises(DriverError):
        host.create(ROOT, "..")


def test_editing_a_base_file_copies_it_up_and_leaves_the_base_alone(env):
    make, snap, _ = env
    host = make()
    ino = host.lookup(host.lookup(ROOT, "models"), "a.bin")
    handle = host.open(ino, 0o2)
    host.write(handle, 1499, b"ZZ")
    host.release(handle)
    data = read_all(host, "models/a.bin")
    assert data[1497:1503] == b"AAZZBB"[0:0] + b"AAZZBB" and len(data) == 2500
    assert host.diff()["modified"] == ["models/a.bin"]
    assert snap.files["models/a.bin"].size == 2500
    handle = host.open(ino, 0o2 | TRUNC)
    host.release(handle)
    assert read_all(host, "models/a.bin") == b""
    host.truncate(host.lookup(ROOT, "README.md"), 5)
    assert read_all(host, "README.md") == b"hello"
    host.truncate(host.lookup(ROOT, "README.md"), 8)
    assert read_all(host, "README.md") == b"hello\0\0\0"
    with pytest.raises(DriverError):
        host.truncate(host.lookup(ROOT, "models"), 1)


def test_delete_rename_mkdir_rmdir(env):
    make, snap, _ = env
    host = make()
    models = host.lookup(ROOT, "models")
    host.unlink(models, "a.bin")
    assert names_of(host, models) == ["deep"]
    with pytest.raises(DriverError):
        host.unlink(models, "a.bin")
    host.rename(ROOT, "README.md", models, "readme.md")
    assert names_of(host, models) == ["deep", "readme.md"] and read_all(host, "models/readme.md") == b"hello world\n"
    host.mkdir(ROOT, "fresh")
    host.rmdir(ROOT, "fresh")
    with pytest.raises(DriverError):
        host.rmdir(ROOT, "models")
    with pytest.raises(DriverError):
        host.mkdir(ROOT, ".av")
    host.rename(ROOT, "models", ROOT, "m2")
    assert names_of(host) == ["m2"] and read_all(host, "m2/deep/b.txt") == b"bee" and read_all(host, "m2/readme.md") == b"hello world\n"
    d = host.diff()
    assert d["added"] == ["m2/deep/b.txt", "m2/readme.md"] and d["removed"] == ["README.md", "models/a.bin", "models/deep/b.txt"]
    sources = host.commit_sources()
    assert sources["models/a.bin"] is None and sources["m2/readme.md"] == {"__base_entry__": "README.md"}


def test_rename_onto_an_existing_file_replaces_it_and_refuses_bad_targets(env):
    make, _, _ = env
    host = make()
    h = host.create(ROOT, "x")
    host.write(h, 0, b"1")
    host.release(h)
    host.rename(ROOT, "x", ROOT, "README.md")
    assert read_all(host, "README.md") == b"1" and "x" not in names_of(host)
    for bad in (lambda: host.rename(ROOT, "nope", ROOT, "y"), lambda: host.rename(ROOT, "README.md", ROOT, "models"),
                lambda: host.rename(ROOT, "models", ROOT, "README.md"), lambda: host.rename(ROOT, "models", host.lookup(ROOT, "models"), "in"),
                lambda: host.rename(ROOT, "README.md", ROOT, "..")):
        with pytest.raises(DriverError):
            bad()


def test_the_overlay_survives_a_restart_and_a_torn_journal_tail(env):
    make, _, tmp = env
    host = make()
    h = host.create(ROOT, "keep.txt")
    host.write(h, 0, b"kept")
    host.release(h)
    host.unlink(host.lookup(ROOT, "models"), "a.bin")
    host.mkdir(ROOT, "d")
    host.chmod(host.lookup(ROOT, "keep.txt"), 0o755)
    with open(tmp / "ov" / "journal.log", "ab") as j:
        j.write(b'{"k": 0, "a": {"t": "write", "path": "torn.txt", "fid": 9}}\n{"k": 0, "a": {"t')
    again = make()
    assert names_of(again) == ["README.md", "d", "keep.txt", "models"] and names_of(again, again.lookup(ROOT, "models")) == ["deep"]
    assert read_all(again, "keep.txt") == b"kept" and again.getattr(again.lookup(ROOT, "keep.txt")).mode == 0o755
    assert not (tmp / "ov" / "files" / "9").exists()
    third = make()
    assert names_of(third) == names_of(again)


def test_discard_returns_to_the_base_and_needs_closed_files(env):
    make, snap, tmp = env
    host = make()
    h = host.create(ROOT, "tmp.txt")
    with pytest.raises(DriverError):
        host.discard()
    host.release(h)
    host.unlink(ROOT, "README.md") if False else host.unlink(host.lookup(ROOT, "models"), "a.bin")
    host.discard()
    assert not host.dirty() and names_of(host) == ["README.md", "models"]
    # the only file left is the one the restore point made before discarding still needs
    assert [p["reason"] for p in host.points()] == ["before discard"] and len(list((tmp / "ov" / "files").iterdir())) == 1
    assert read_all(host, "models/a.bin")[:3] == b"AAA" and make().dirty() is False


def test_unmount_refuses_unsaved_changes_unless_discarded(env):
    make, _, tmp = env
    host = make()
    h = host.create(ROOT, "n")
    host.release(h)
    with pytest.raises(DriverError) as caught:
        host.unmount()
    assert caught.value.reason == "mount_failed" and host.state == mountstate.ACTIVE
    assert host.unmount(discard=True) == mountstate.UNMOUNTED and not (tmp / "ov").exists()


def test_a_temporary_overlay_is_removed_on_unmount(env):
    make, _, tmp = env
    host = make(temporary=True)
    assert host.unmount() == mountstate.UNMOUNTED and not (tmp / "ov").exists()


def test_reads_on_an_unmounting_overlay_fail_and_open_files_follow_renames(env):
    make, _, _ = env
    host = make()
    ino = host.lookup(ROOT, "README.md")
    handle = host.open(ino)
    host.rename(ROOT, "README.md", ROOT, "moved.md")
    assert host.read(handle, 0, 5) == b"hello" and host.getattr(ino).size == 12
    host.unmount(discard=True)
    with pytest.raises(DriverError):
        host.read(handle, 0, 1)
    with pytest.raises(DriverError):
        host.open(host.lookup(ROOT, "moved.md")) if False else host.read(999, 0, 1)


def test_misc_errors_and_settle(env):
    make, _, _ = env
    host = make()
    with pytest.raises(DriverError):
        host.lookup(ROOT, "missing")
    with pytest.raises(DriverError):
        host.lookup(ROOT, "..")
    with pytest.raises(DriverError):
        host.open(host.lookup(ROOT, "models"))
    with pytest.raises(DriverError):
        host.readdir(host.lookup(ROOT, "README.md"))
    ro = host.open(host.lookup(ROOT, "README.md"))
    with pytest.raises(DriverError):
        host.write(ro, 0, b"x")
    host.release(ro)
    h = host.create(ROOT, "s.txt")
    with pytest.raises(DriverError):
        host.write(h, -1, b"x")
    assert host.settle(0) == []
    host.release(h)
    assert host.settle(0) == ["s.txt"] and host.settle(3600) == []
    host.chmod(host.lookup(ROOT, "models"), 0o755)
    os.environ.pop("X_UNUSED", None)


def test_an_overlay_of_another_version_is_refused(env, tmp_path):
    make, snap, tmp = env
    make().create(ROOT, "n")
    other = Snapshot("d" * 64, "main", 1.0, snap.files)
    host = make()
    with pytest.raises(DriverError):
        Overlay(other, host.service, tmp / "ov")


def test_unsaved_changes_come_back_at_the_same_place(env, tmp_path):
    """The runtime died with an unnamed editable mount: the next mount there must show the changes again."""
    from av_driver.fs.overlay import folder_for

    make, snap, tmp = env
    base, point = tmp_path / "overlays", str(tmp_path / "m")
    first = folder_for(base, point, "repo", "one")
    host = Overlay(snap, make().service, first)
    assert folder_for(base, point, "repo", "two") == base / "two"  # nothing was changed yet: a fresh folder
    host.release(host.create(ROOT, "n"))
    assert folder_for(base, point, "repo", "three") == first
    assert folder_for(base, point, "another repo", "four") == base / "four"
    assert folder_for(base, str(tmp_path / "elsewhere"), "repo", "five") == base / "five"
    (base / "two" / "owner.json").write_bytes(b"{torn")  # a damaged record is passed over
    assert folder_for(base, point, "repo", "six") == first
    other = Snapshot("d" * 64, "main", 1.0, snap.files)
    with pytest.raises(DriverError, match=f"--ref {snap.commit}"):
        Overlay(other, host.service, first)
    host.discard()  # nothing left to keep: the folder serves any version
    Overlay(other, host.service, first)
    assert folder_for(base, point, "repo", "seven") == base / "seven"


def test_a_large_file_is_copied_only_where_it_is_written(env, monkeypatch):
    from av_driver.fs import lazyfile

    monkeypatch.setattr(lazyfile, "LAZY_FROM", 1000)
    monkeypatch.setattr(lazyfile, "BLOCK", 256)
    make, snap, tmp = env
    whole = b"A" * 1500 + b"B" * 1000
    host = make()
    ino = host.lookup(host.lookup(ROOT, "models"), "a.bin")
    handle = host.open(ino, W)
    assert host.write(handle, 1600, b"xy") == 2
    expected = whole[:1600] + b"xy" + whole[1602:]
    assert host.read(handle, 1590, 20) == expected[1590:1610]
    host.release(handle)
    upper = next(p for p in (tmp / "ov" / "files").iterdir() if p.name.isdigit())
    assert lazyfile.sidecar(upper).exists() and upper.read_bytes()[:256] == bytes(256)  # nothing but block 6 was fetched
    assert host.getattr(ino).size == 2500 and host.diff()["modified"] == ["models/a.bin"]

    again = make()  # a restart: the block list and the journal are on disk
    assert read_all(again, "models/a.bin") == expected
    again.save_point("kept")  # pins the partial file
    handle = again.open(again.lookup(again.lookup(ROOT, "models"), "a.bin"), W)  # the writer gets its own full copy
    again.write(handle, 0, b"z")
    again.release(handle)
    assert read_all(again, "models/a.bin") == b"z" + expected[1:]
    assert again.commit_sources()["models/a.bin"].read_bytes() == b"z" + expected[1:]
    again.truncate(again.lookup(again.lookup(ROOT, "models"), "a.bin"), 3)
    assert read_all(again, "models/a.bin") == b"z" + expected[1:3]
    again.discard()
    assert read_all(again, "models/a.bin") == whole


def test_a_deleted_partial_file_is_forgotten_before_the_next_commit(env, monkeypatch):
    """A large file was partly copied and then deleted; committing afterwards must not try to finish the copy."""
    from av_driver.fs import lazyfile

    monkeypatch.setattr(lazyfile, "LAZY_FROM", 1000)
    monkeypatch.setattr(lazyfile, "BLOCK", 256)
    make, snap, _tmp = env
    host = make()
    models = host.lookup(ROOT, "models")
    handle = host.open(host.lookup(models, "a.bin"), W)
    host.write(handle, 0, b"n")
    host.release(handle)
    host.unlink(models, "a.bin")
    host.rebase(snap)
    assert read_all(host, "models/a.bin") == b"A" * 1500 + b"B" * 1000 and not host.dirty()


def test_a_partial_file_is_completed_before_the_mounted_version_changes(env, monkeypatch):
    from av_driver.fs import lazyfile

    monkeypatch.setattr(lazyfile, "LAZY_FROM", 1000)
    monkeypatch.setattr(lazyfile, "BLOCK", 256)
    make, snap, tmp = env
    host = make(adopt=True)
    handle = host.open(host.lookup(host.lookup(ROOT, "models"), "a.bin"), W)
    host.write(handle, 0, b"n")
    newer = Snapshot("d" * 64, "main", snap.timestamp, {p: e for p, e in snap.files.items() if p != "models/a.bin"})
    host.adopt_commit(newer, {})  # the new version no longer has the file it was copied from
    assert host.read(handle, 0, 3) == b"nAA" and host.read(handle, 2499, 9) == b"B"
    host.release(handle)
    assert not list((tmp / "ov" / "files").glob("*.lazy"))


def test_a_file_parked_by_fuse_is_neither_shown_nor_committed(env):
    make, _, _ = env
    host = make()
    handle = host.create(ROOT, ".fuse_hidden0000000300000001")
    host.write(handle, 0, b"still open somewhere")
    host.release(handle)
    assert names_of(host) == ["README.md", "models"] and not host.dirty() and host.commit_sources() == {}

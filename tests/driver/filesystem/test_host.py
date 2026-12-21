"""The adapter-neutral mount: names, attributes, listings, reads and unmounting of a pinned snapshot."""
from __future__ import annotations

import json

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs.host import MountHost
from av_driver.fs.tree import DIR, FILE, ROOT, Tree
from av_driver.io.engine import Engine
from av_driver.rules import mountstate
from av_sdk.storage import FileEntry, Piece, Snapshot
from tests.driver.io.faultsource import FaultySource, digest_of


def entry(path, source, *chunks, blocks=None):
    pieces, offset = [], 0
    for chunk in chunks:
        pieces.append(Piece(source.add(chunk), offset, len(chunk)))
        offset += len(chunk)
    whole = b"".join(chunks)
    return FileEntry(path, len(whole), digest_of(whole), "artifact", "layers", tuple(pieces), blocks)


@pytest.fixture
def mount(tmp_path):
    source = FaultySource()
    files = {
        "README.md": entry("README.md", source, b"hello world\n"),
        "models/a.bin": entry("models/a.bin", source, b"A" * 1500, b"B" * 1000, b"C" * 7),
        "models/deep/b.txt": entry("models/deep/b.txt", source, b"bee"),
        "empty": entry("empty", source),
    }
    snap = Snapshot("c" * 64, "main", 1_700_000_000.0, files)
    cache = Cache(tmp_path / "cache", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 20))
    host = MountHost(snap, service)
    yield host, source
    engine.close()
    cache.close()


def test_listing_and_attributes_never_fetch_content(mount):
    host, source = mount
    root = host.readdir(ROOT)
    assert [(n, k) for n, _i, k in root] == [("README.md", FILE), ("empty", FILE), ("models", DIR)]
    models = host.lookup(ROOT, "models")
    assert [n for n, _i, _k in host.readdir(models)] == ["a.bin", "deep"]
    stat = host.getattr(host.lookup(models, "a.bin"))
    assert (stat.kind, stat.size, stat.mode, stat.mtime) == (FILE, 2507, 0o444, 1_700_000_000.0)
    assert host.getattr(models).mode == 0o555 and host.getattr(ROOT).kind == DIR
    assert source.reads == []


def test_paging_and_unknown_names(mount):
    host, _ = mount
    assert [n for n, *_ in host.readdir(ROOT, 1, 1)] == ["empty"] and host.readdir(ROOT, 99) == []
    for bad in ("nope", "..", "", "a/b"):
        with pytest.raises(DriverError) as caught:
            host.lookup(ROOT, bad)
        assert caught.value.reason == "not_found"
    for call in (lambda: host.getattr(9999), lambda: host.readdir(9999), lambda: host.readdir(host.lookup(ROOT, "README.md")),
                 lambda: host.open(9999), lambda: host.open(ROOT)):
        with pytest.raises(DriverError) as caught:
            call()
        assert caught.value.reason == "not_found"


def test_reads_join_pieces_exactly_at_every_offset(mount):
    host, _ = mount
    data = b"A" * 1500 + b"B" * 1000 + b"C" * 7
    handle = host.open(host.lookup(host.lookup(ROOT, "models"), "a.bin"))
    for offset, length in [(0, 2507), (1499, 2), (1500, 1), (2499, 100), (2507, 5), (3000, 5), (10, 0), (0, 1), (-4, 3)]:
        assert host.read(handle, offset, length) == data[max(0, offset):max(0, offset) + length], (offset, length)
    assert host.read(handle, 0, -1) == b""
    empty = host.open(host.lookup(ROOT, "empty"))
    assert host.read(empty, 0, 10) == b""
    host.release(handle)
    with pytest.raises(DriverError):
        host.read(handle, 0, 1)


def test_writing_is_refused_with_read_only(mount):
    host, _ = mount
    ino = host.lookup(ROOT, "README.md")
    for flags in (0o1, 0o2, 0o100, 0o1000, 0o2000):
        with pytest.raises(DriverError) as caught:
            host.open(ino, flags)
        assert caught.value.reason == "read_only"
    assert host.open_count() == 0


def test_damaged_bytes_become_an_error_never_data(mount):
    host, source = mount
    piece = host.snapshot.files["README.md"].pieces[0].digest
    source.script[piece] = ["bad", "bad"]
    handle = host.open(host.lookup(ROOT, "README.md"))
    with pytest.raises(Exception) as caught:
        host.read(handle, 0, 5)
    assert "hash" in str(caught.value)


def test_unmount_drains_and_refuses_new_reads(mount):
    host, _ = mount
    handle = host.open(host.lookup(ROOT, "README.md"))
    assert host.unmount() == mountstate.UNMOUNTED
    with pytest.raises(DriverError) as caught:
        host.read(handle, 0, 1)
    assert caught.value.reason == "switched_off"
    with pytest.raises(DriverError):
        host.open(host.lookup(ROOT, "README.md"))
    assert host.finish_unmount() == mountstate.UNMOUNTED


def test_a_dirty_overlay_needs_an_explicit_discard(mount):
    host, _ = mount
    with pytest.raises(DriverError) as caught:
        host.unmount(dirty=True)
    assert caught.value.reason == "mount_failed" and host.state == mountstate.ACTIVE
    assert host.unmount(dirty=True, discard=True) == mountstate.UNMOUNTED


def test_unmount_waits_for_running_reads_until_the_deadline(mount):
    host, _ = mount
    host._running = 1  # a read in flight
    assert host.unmount() == mountstate.DRAINING
    assert host.finish_unmount() == mountstate.DRAINING
    assert host.finish_unmount(deadline_passed=True) == mountstate.UNMOUNTED


def test_idle_callback_fires_after_the_last_read(mount):
    host, _ = mount
    calls = []
    host._on_idle = lambda: calls.append(1)
    handle = host.open(host.lookup(ROOT, "README.md"))
    host.read(handle, 0, 3)
    assert calls == [1]


def test_blocks_are_used_for_a_single_piece_file_with_a_list(tmp_path):
    source = FaultySource()
    cache = Cache(tmp_path / "c", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "s", MemoryCache(1 << 20))
    data = bytes(range(256)) * 20
    oid = source.add(data)
    doc = {"av_blocks": 1, "block": 1000, "object": oid, "size": len(data),
           "sha256": [digest_of(data[i:i + 1000]) for i in range(0, len(data), 1000)]}
    lid = source.add(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode())
    file = FileEntry("big", len(data), oid, "artifact", "whole", (Piece(oid, 0, len(data)),), lid)
    host = MountHost(Snapshot("d" * 64, "main", 1.0, {"big": file}), service, RangedReader(service, source))
    handle = host.open(host.lookup(ROOT, "big"))
    assert host.read(handle, 2500, 100) == data[2500:2600]
    assert sorted(s for d, s in source.reads if d == oid) == [2000]  # one block, not the whole object
    engine.close()
    cache.close()


def test_tree_refuses_bad_paths_and_finds_case_collisions():
    source = FaultySource()
    with pytest.raises(ValueError):
        Tree.from_snapshot(Snapshot("e" * 64, "x", 1.0, {"a/../b": entry("a/../b", source, b"x")}))
    tree = Tree.from_snapshot(Snapshot("e" * 64, "x", 1.0, {"Read": entry("Read", source, b"x"), "read": entry("read", source, b"y"),
                                                           "d/one": entry("d/one", source, b"z")}))
    assert tree.case_collisions() == [("Read", "read")] and len(tree) == 5
    assert tree.node(999) is None and tree.readdir(999) == [] and tree.readdir(tree.lookup(ROOT, "Read")) == []
    assert tree.lookup(ROOT, "d") is not None and tree.commit == "e" * 64

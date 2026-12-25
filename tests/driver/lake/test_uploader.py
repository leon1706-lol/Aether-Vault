"""Write-back to a source without a mount: conflicts, a source that fails, the limit on unsent data."""
from __future__ import annotations

import time
import types

import pytest

from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.lake.blocks import Blocks
from av_driver.lake.host import LakeOverlay
from av_driver.lake.listing import entry_of
from av_driver.lake.writeback import Uploader
from av_sdk import storage
from av_sdk.storage import Snapshot


@pytest.fixture
def made(tmp_path):
    root, work = tmp_path / "source", tmp_path / "work"
    root.mkdir()
    (root / "a.txt").write_bytes(b"alpha")
    (root / "b.txt").write_bytes(b"beta")
    library = storage.data_sources()
    source = library.open_source(str(root))
    cache = Cache(work / "cache", budget_bytes=1 << 30)
    blocks = Blocks(source, cache, "t", work / "blocks", errors=library.SourceError)
    files = {e.path: entry_of(e.path, e.size, e.version) for e in source.entries()}
    overlay = LakeOverlay(str(root), blocks, Snapshot("", str(root), 0.0, files, verified=False), work / "up")
    writers = []

    def writer(**kw):
        writers.append(Uploader(overlay, source, library.SourceError, **{"settle": 0.0, **kw}))
        return writers[-1]

    def write(name, data, new=True):
        handle = overlay.create(1, name) if new else overlay.open(overlay.lookup(1, name), 0o2)
        overlay.write(handle, 0, data)
        overlay.release(handle)

    yield types.SimpleNamespace(root=root, overlay=overlay, source=source, writer=writer, write=write, errors=library.SourceError)
    for each in writers:
        each.stop(final=False)
    blocks.close()
    cache.close()


def test_someone_else_changed_the_same_file(made):
    writer = made.writer()
    made.write("a.txt", b"mine!", new=False)
    time.sleep(0.02)
    (made.root / "a.txt").write_bytes(b"theirs, longer")
    writer.run_once(final=True)
    assert [c["path"] for c in writer.conflicts] == ["a.txt"]
    aside = writer.conflicts[0]["kept_as"]
    assert (made.root / aside).read_bytes() == b"mine!" and (made.root / "a.txt").read_bytes() == b"theirs, longer"


def test_the_source_already_holds_our_bytes(made):
    writer = made.writer()
    made.write("new.txt", b"same bytes")
    (made.root / "new.txt").write_bytes(b"same bytes")
    writer.run_once(final=True)
    assert not writer.conflicts and not writer.status()["local"]


def test_a_file_changed_elsewhere_is_not_deleted(made):
    writer = made.writer()
    made.overlay.unlink(1, "b.txt")
    time.sleep(0.02)
    (made.root / "b.txt").write_bytes(b"changed by someone")
    writer.run_once(final=True)
    assert (made.root / "b.txt").exists() and "was not deleted" in writer.conflicts[0]["message"]


@pytest.mark.parametrize("reason, online", [("unavailable", False), ("refused", True), (None, False)])
def test_a_source_that_fails_keeps_the_file_for_later(made, monkeypatch, reason, online):
    writer = made.writer()
    made.write("new.txt", b"x")
    error = OSError("disk") if reason is None else made.errors(reason, "source says no")

    def fail(*_):
        raise error

    monkeypatch.setattr(made.source, "put", fail)
    writer.run_once(final=True)
    assert writer.last_error and writer.online is online and writer.pending()["local"] == ["new.txt"]
    with pytest.raises(DriverError, match="doesn't have new.txt yet"):
        writer.sync_file("new.txt")


def test_a_cache_that_cannot_take_the_upload_does_not_stop_it(made, monkeypatch):
    def full(*_):
        raise OSError("full")

    monkeypatch.setattr(made.overlay.blocks, "seed", full)
    writer = made.writer(sync=True)
    made.write("new.txt", b"x")
    writer.sync_file("new.txt")
    assert (made.root / "new.txt").read_bytes() == b"x"


def test_writing_waits_while_too_much_is_unsent_and_the_loop_sends(made):
    writer = made.writer(limit=8)
    made.write("new.txt", b"12345678")
    assert writer.unsent_bytes() == 8
    writer._stop.set()
    with pytest.raises(DriverError, match="too much is waiting"):
        writer.gate(100)
    writer._stop.clear()
    writer.paused = True
    writer.start(every=0.02)
    end = time.time() + 20
    while not (made.root / "new.txt").exists() and time.time() < end:
        time.sleep(0.02)
    writer.stop()
    assert (made.root / "new.txt").read_bytes() == b"12345678"


def test_the_same_size_is_not_the_same_file(made):
    writer = made.writer()
    made.write("a.txt", b"mine!", new=False)
    time.sleep(0.02)
    (made.root / "a.txt").write_bytes(b"their")
    writer.run_once(final=True)
    assert [c["path"] for c in writer.conflicts] == ["a.txt"] and (made.root / "a.txt").read_bytes() == b"their"


def test_a_delete_the_source_cannot_do_is_tried_again_later(made, monkeypatch):
    writer = made.writer()
    made.overlay.unlink(1, "b.txt")

    def fail(*_):
        raise made.errors("unavailable", "source says no")

    monkeypatch.setattr(made.source, "delete", fail)
    writer.run_once(final=True)
    assert writer.last_error and (made.root / "b.txt").exists()

"""Paths that only a damaged or unusual input takes, across the SDK contract, the engine, data folders and workloads."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver.data import gguf
from av_driver.errors import DriverError
from av_driver.io import engine as engine_mod
from av_driver.lake import host as lake_host
from av_sdk import storage


def test_a_local_store_that_cannot_say_how_it_holds_a_piece():
    def fails(digest):
        raise OSError("gone")

    stub = SimpleNamespace(source=SimpleNamespace(raw_path_or_none=fails))
    assert engine_mod.Engine._compressed(stub, "a" * 64) is False


def test_a_data_folder_knows_its_size_and_which_entries_are_files():
    host = object.__new__(lake_host.LakeHost)
    host.tree = SimpleNamespace(total_size=lambda: 7)
    assert host.total_size() == 7
    host.node = lambda ino: None
    with pytest.raises(DriverError, match="not a file of this source"):
        host.provenance_of(1)


def test_a_remote_address_is_recognised_or_refused(monkeypatch):
    from av_cli import driver_repo

    monkeypatch.setattr(driver_repo, "remote_spec", lambda spec, root: {"kind": "remote", "root": str(root)})
    assert storage.remote_spec("remote://p", ".") == {"kind": "remote", "root": "."}


def test_gguf_tensors_named_twice_are_refused_and_unsized_ones_take_the_room_to_the_next(monkeypatch):
    class File:
        def __init__(self, entry, read):
            self.entry = entry

        def read_range(self, offset, length):
            if length < 3000:
                raise storage.StorageError("validation", "short", "short")
            return b""

        def check(self, start, rows):
            self.rows = rows

    entry = SimpleNamespace(kind="whole", size=10_000, path="m.gguf", pieces=())
    monkeypatch.setattr(gguf, "TensorFile", File, raising=False)
    monkeypatch.setattr(gguf, "entry_of", lambda snapshot, path: entry, raising=False)
    monkeypatch.setattr(gguf, "FIRST_READ", 1024)
    twice = [("a", "F32", (1,), 0, None), ("a", "F32", (1,), 100, 4)]
    monkeypatch.setattr(storage, "gguf_tensors", lambda data: (0, twice))
    reads = []
    original = File.read_range

    def read_range(self, offset, length):
        reads.append(length)
        if length < 3000:
            monkeypatch.setattr(storage, "gguf_tensors", short)
        else:
            monkeypatch.setattr(storage, "gguf_tensors", lambda data: (0, twice))
        return original(self, offset, 3000)

    def short(data):
        raise storage.StorageError("validation", "short", "short")

    File.read_range = read_range
    monkeypatch.setattr(storage, "gguf_tensors", short)
    with pytest.raises(DriverError, match="twice"):
        gguf.open_gguf(None, "m.gguf", None)
    assert reads[1] == 2 * reads[0]

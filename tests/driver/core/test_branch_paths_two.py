"""More of the other sides: bounds, short reads, empty intersections and files that are not what they claim."""
from __future__ import annotations

import io
import json
import threading
import zipfile
from types import SimpleNamespace

import pytest

from av_driver import errors
from av_driver.accel import affinity, backend
from av_driver.cache.service import ObjectService
from av_driver.core import trace
from av_driver.data import checkpoints, tensorfile
from av_driver.errors import DriverError
from av_sdk import storage


def test_an_error_that_is_the_drivers_already_is_kept():
    mine = DriverError("validation", "x")
    assert errors.as_driver_error(mine) is mine


def test_a_copy_that_would_leave_its_buffer_is_refused():
    memory = backend.StandinMemory()
    with pytest.raises(DriverError, match="left its buffer"):
        memory._find(1 << 40, 4)


def test_a_thread_is_not_pinned_to_processors_it_may_not_use(monkeypatch):
    put = []
    monkeypatch.setattr(affinity, "cpus_near", lambda bus: {7})
    monkeypatch.setattr(affinity.os, "sched_getaffinity", lambda pid: {0}, raising=False)
    monkeypatch.setattr(affinity.os, "sched_setaffinity", lambda pid, cpus: put.append(cpus), raising=False)
    affinity.near("0000:01:00.0")
    assert not put


def test_pieces_that_end_early_are_reported():
    entry = storage.FileEntry("f", 10, "a" * 64, "artifact", "whole", (storage.Piece("a" * 64, 0, 10),))
    with pytest.raises(DriverError, match="ended before"):
        tensorfile.TensorFile(entry, lambda digest, size, offset, length: b"x").read_range(0, 5)


def test_a_piece_that_was_closed_or_may_not_be_read_is_not_served_from_the_open_ones():
    service = object.__new__(ObjectService)
    handle = io.BytesIO(b"abc")
    handle.close()
    service._open = __import__("collections").OrderedDict({"d": (None, handle, threading.Lock())})
    service._open_lock, service.scope = threading.Lock(), "s"
    service.cache = SimpleNamespace(may_read=lambda scope, digest: True, open=lambda scope, digest: None)
    assert service._read_open("d", 0, 3) is None
    service._keep_open("d")
    assert list(service._open) == ["d"]


@pytest.mark.parametrize("limit,value,says", [("MAX_MEMBERS", 0, "too many members"), ("MAX_PICKLE", 0, "too large")])
def test_a_checkpoint_archive_that_is_too_big(monkeypatch, limit, value, says):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("model/data.pkl", b"\x80\x02.")
    data = packed.getvalue()
    entry = storage.FileEntry("m.pt", len(data), "a" * 64, "artifact", "whole", (storage.Piece("a" * 64, 0, len(data)),))
    snapshot = storage.Snapshot("0" * 64, "", 0.0, {"m.pt": entry})

    def read(digest, size, offset, length):
        return data[offset:offset + length]

    monkeypatch.setattr(checkpoints, limit, value)
    with pytest.raises(DriverError, match=says):
        checkpoints.checkpoint_info(snapshot, "m.pt", read)
    monkeypatch.undo()
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("model/other", b"1")
    data = empty.getvalue()
    other = storage.FileEntry("o.pt", len(data), "b" * 64, "artifact", "whole", (storage.Piece("b" * 64, 0, len(data)),))
    found = checkpoints.checkpoint_info(storage.Snapshot("0" * 64, "", 0.0, {"o.pt": other}), "o.pt", read)
    assert found.format == "torch-zip" and not found.globals


def test_a_recorded_history_may_trust_only_what_can_be_served():
    digest = "a" * 64
    lines = [json.dumps({"e": "serve", "d": digest}), json.dumps({"e": "trust", "d": digest})]
    assert trace.check(lines)
    assert trace.check([json.dumps({"e": "trust", "d": digest})], allow_trust=True) == []

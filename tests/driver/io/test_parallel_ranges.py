"""Large objects arrive in parallel ranges: exact bytes, only missing ranges again after an error, never a wrong file."""
from __future__ import annotations

import hashlib
import threading

import pytest

from av_driver.io import engine as engine_mod
from av_sdk.storage import Capabilities, ObjectSource, StorageError

DATA = bytes(range(256)) * 40  # 10,240 bytes
DIGEST = hashlib.sha256(DATA).hexdigest()


class Source(ObjectSource):
    def __init__(self, ranges=True, local=False, fail=(), short=(), data=DATA):
        self.ranges, self.local, self.fail, self.short, self.data = ranges, local, set(fail), set(short), data
        self.asked: list[tuple[int, int | None]] = []
        self.open = self.most = 0
        self.lock = threading.Lock()

    def capabilities(self):
        return Capabilities(range_reads=self.ranges, batch_download=False, resume=True, compressed_objects=False,
                            local=self.local)

    def read(self, digest, start=0, end=None, cancel=None):
        with self.lock:
            self.asked.append((start, end))
            self.open += 1
            self.most = max(self.most, self.open)
            failing = start in self.fail
            self.fail.discard(start)
            cut = start in self.short
            self.short.discard(start)
        try:
            if failing:
                raise StorageError("validation", "reset", "remote_error")
            piece = self.data[start:end]
            yield piece[:-1] if cut else piece
        finally:
            with self.lock:
                self.open -= 1


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(engine_mod, "PARALLEL_BYTES", 4000)
    monkeypatch.setattr(engine_mod, "RANGE_BYTES", 1000)


def fetch(tmp_path, source, **more):
    engine = engine_mod.Engine(source, tmp_path, sleep=lambda _s: None, **more)
    try:
        return engine.submit(DIGEST, len(DATA)).result(20), engine
    finally:
        engine.close()


def test_the_ranges_give_the_exact_file_within_the_request_limit(tmp_path):
    source = Source()
    path, engine = fetch(tmp_path, source, workers=3)
    assert path.read_bytes() == DATA and len(source.asked) == 11 and source.most <= 3
    assert list(tmp_path.iterdir()) == [path] and 1 <= engine.connections <= 3


@pytest.mark.parametrize("how", ["fail", "short"])
def test_only_what_is_missing_is_asked_again(tmp_path, how):
    source = Source(**{how: {2000}})
    path, _engine = fetch(tmp_path, source)
    starts = [start for start, _end in source.asked]
    assert path.read_bytes() == DATA and starts.count(2000) == 2 and starts.count(0) == 1


def test_a_wrong_file_is_tried_once_more_and_then_refused(tmp_path):
    source = Source(data=b"x" + DATA[1:])
    with pytest.raises(StorageError, match="does not match"):
        fetch(tmp_path, source)
    assert len(source.asked) == 22 and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("source,workers", [(Source(ranges=False), 8), (Source(local=True), 8), (Source(), 1)])
def test_one_stream_where_ranges_do_not_help(tmp_path, source, workers):
    source.asked.clear()
    path, _engine = fetch(tmp_path, source, workers=workers)
    assert path.read_bytes() == DATA and source.asked == [(0, None)]

"""Many small pieces from a registry are fetched in batches; whatever a batch does not bring is fetched one by one."""
from __future__ import annotations

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.io import transfers
from av_driver.io.engine import Engine
from av_sdk.storage import Capabilities, StorageError
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")


class Batching(FaultySource):
    offered, refuse, skip = True, False, 0

    def __init__(self):
        super().__init__()
        self.batches: list[int] = []

    def capabilities(self):
        return Capabilities(range_reads=True, batch_download=self.offered, resume=True, compressed_objects=False, local=False)

    def download_objects_batch(self, items):
        self.batches.append(len(items))
        if self.refuse:
            raise StorageError("auth_failed", "the registry refused the credential")
        got = list(items)[self.skip:]
        for digest in got:
            items[digest].write_bytes(self.objects[digest])
        return set(got)


@pytest.fixture
def area(tmp_path, monkeypatch):
    monkeypatch.setattr(transfers, "BATCH_FILES", 10)
    source = Batching()
    pieces = {source.add(b"piece %d" % n): len(b"piece %d" % n) for n in range(25)}
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "remote:abc")
    yield cache, service, source, pieces
    service.close()
    engine.close()
    cache.close()


def test_small_pieces_come_in_batches_and_are_all_readable(area):
    cache, service, source, pieces = area
    for future in service.warm(pieces):
        future.result(20)
    assert source.batches == [10, 10, 5] and source.reads == []
    assert all(cache.may_read("remote:abc", digest) for digest in pieces)


def test_what_a_batch_leaves_out_is_fetched_one_by_one(area):
    cache, service, source, pieces = area
    source.skip = 3
    for future in service.warm(pieces):
        future.result(20)
    assert len(source.reads) == 9 and all(cache.may_read("remote:abc", digest) for digest in pieces)


@pytest.mark.parametrize("offered,count", [(False, 25), (True, 7)])
def test_no_batch_where_the_registry_has_none_or_too_little_is_asked(area, offered, count):
    _, service, source, pieces = area
    source.offered = offered
    for future in service.warm(dict(list(pieces.items())[:count])):
        future.result(20)
    assert source.batches == [] and len(source.reads) == count


def test_a_refused_batch_fails_every_piece_of_it(area):
    _, service, source, pieces = area
    source.refuse = True
    for future in service.warm(pieces):
        with pytest.raises(StorageError):
            future.result(20)

def test_a_piece_the_cache_cannot_take_says_so_on_its_own_future(area, monkeypatch):
    cache, service, _, pieces = area

    def full(*_, **__):
        raise OSError("no space left")

    monkeypatch.setattr(cache, "adopt", full)
    for future in service.warm(pieces):
        with pytest.raises(OSError, match="no space"):
            future.result(20)


def test_a_reader_joins_the_batch_in_flight_or_takes_a_piece_out_of_line(area):
    import threading

    cache, service, source, pieces = area
    started, go = threading.Event(), threading.Event()
    fetch = source.download_objects_batch

    def slow(items):
        started.set()
        go.wait(20)
        return fetch(items)

    source.download_objects_batch = slow
    futures = service.warm(pieces)
    assert started.wait(20)
    digests = list(pieces)
    assert len(service.warm(pieces)) == 25  # a second warm-up asks for nothing again
    assert service.read(digests[-1], pieces[digests[-1]], 0, 5) == b"piece"  # still in line: fetched at once
    joined = []
    reader = threading.Thread(target=lambda: joined.append(service.read(digests[0], pieces[digests[0]], 0, 5)))
    reader.start()
    go.set()
    reader.join(20)
    for future in futures:
        future.result(20)
    assert joined == [b"piece"] and [d for d, _ in source.reads] == [digests[-1]] and sum(source.batches) == 24
    assert not service._batched and not service._untaken


def test_a_reader_of_a_failed_batch_asks_again_itself(area):
    cache, service, source, pieces = area
    digest = next(iter(pieces))
    from concurrent.futures import Future

    failed: Future = Future()
    failed.set_exception(StorageError("validation", "broken"))
    service._batched[digest] = failed
    assert service.read(digest, pieces[digest], 0, 5) == b"piece"

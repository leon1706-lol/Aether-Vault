"""Range reads by checksum list: only the touched blocks cross the network, every block is checked."""
from __future__ import annotations

import hashlib
import json

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.cache.ranged import RangedReader, parse_list
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource, digest_of

pytestmark = pytest.mark.usefixtures("traced")

B = 1000


def make_list(object_id, data, **change):
    block = B
    doc = {"av_blocks": 1, "block": block, "object": object_id, "size": len(data),
           "sha256": [digest_of(data[i:i + block]) for i in range(0, len(data), block)]}
    doc.update(change)
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()


@pytest.fixture
def setup(tmp_path):
    source = FaultySource()
    cache = Cache(tmp_path / "cache", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "alice", MemoryCache(1 << 20))
    data = bytes(range(256)) * 40  # 10240 bytes, 11 blocks, the last one short
    object_id = source.add(data)
    list_bytes = make_list(object_id, data)
    list_id = source.add(list_bytes)
    yield source, service, data, object_id, list_id, len(list_bytes)
    engine.close()
    cache.close()


def test_a_range_fetches_only_the_blocks_it_touches(setup):
    source, service, data, oid, lid, lsize = setup
    reader = RangedReader(service, source)
    got = reader.read(oid, len(data), 2500, 1200, lid, lsize)
    assert got == data[2500:3700]
    fetched = sorted(start for digest, start in source.reads if digest == oid)
    assert fetched == [2000, 3000]  # blocks 2 and 3, nothing else
    assert reader.read(oid, len(data), 2500, 1200, lid, lsize) == data[2500:3700]
    assert sorted(start for digest, start in source.reads if digest == oid) == [2000, 3000]  # second time from memory


def test_the_end_of_the_object_and_odd_ranges(setup):
    source, service, data, oid, lid, lsize = setup
    reader = RangedReader(service, source)
    assert reader.read(oid, len(data), 10000, 5000, lid, lsize) == data[10000:]
    assert reader.read(oid, len(data), 0, 0, lid, lsize) == b"" and reader.read(oid, len(data), len(data), 10, lid, lsize) == b""
    assert reader.read(oid, len(data), -5, 3, lid, lsize) == data[:3]


def test_a_block_with_wrong_bytes_is_never_served(setup):
    source, service, data, oid, lid, lsize = setup
    source.script[oid] = ["bad"]
    with pytest.raises(DriverError) as caught:
        RangedReader(service, source).read(oid, len(data), 0, 10, lid, lsize)
    assert caught.value.code == "integrity_failed"


def test_a_list_for_another_object_is_not_used_and_the_whole_object_is(setup):
    source, service, data, oid, lid, lsize = setup
    wrong = source.add(make_list("f" * 64, data))
    reader = RangedReader(service, source)
    assert reader.read(oid, len(data), 100, 50, wrong, len(source.objects[wrong])) == data[100:150]
    assert service.cache.may_read("alice", oid)  # fell back to downloading and verifying the whole object


def test_no_list_means_the_whole_object(setup):
    source, service, data, oid, lid, lsize = setup
    assert RangedReader(service, source).read(oid, len(data), 5, 5) == data[5:10]
    assert service.cache.may_read("alice", oid)


def test_a_cached_object_is_read_from_the_cache(setup):
    source, service, data, oid, lid, lsize = setup
    service.get(oid, len(data)).close()
    before = len(source.reads)
    assert RangedReader(service, source).read(oid, len(data), 3000, 10, lid, lsize) == data[3000:3010]
    assert len(source.reads) == before


def test_no_memory_cache_still_reads_blocks(tmp_path):
    source = FaultySource()
    cache = Cache(tmp_path / "c", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "bob")
    data = b"x" * 2500
    oid = source.add(data)
    lid = source.add(make_list(oid, data))
    reader = RangedReader(service, source)
    assert reader.read(oid, len(data), 900, 200, lid, len(source.objects[lid])) == data[900:1100]
    engine.close()
    cache.close()


@pytest.mark.parametrize("change", [
    {"av_blocks": 2}, {"object": "e" * 64}, {"size": 1}, {"block": 0}, {"block": True}, {"sha256": "x"}, {"sha256": []}, {"sha256": [1] * 11},
])
def test_parse_list_refuses_bad_lists(change):
    data = bytes(10240)
    assert parse_list(make_list("o", data, **change), "o", len(data)) is None


def test_parse_list_refuses_non_json_and_accepts_a_good_one():
    assert parse_list(b"\xff", "o", 1) is None and parse_list(b"[]", "o", 1) is None
    data = bytes(10240)
    block, hashes = parse_list(make_list("o", data), "o", len(data))
    assert block == B and hashes[0] == hashlib.sha256(bytes(B)).hexdigest()


def test_an_object_of_a_local_repository_is_taken_without_a_transfer(tmp_path):
    held = tmp_path / "object"
    held.write_bytes(b"the bytes of an object")
    digest = digest_of(held.read_bytes())

    class Local(FaultySource):
        answer: object = held

        def raw_path_or_none(self, wanted):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    source = Local()
    source.add(held.read_bytes())
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "alice")
    try:
        assert engine.durable is False
        with service.get(digest, 22) as lease:
            assert lease.path.read_bytes() == held.read_bytes() and lease.path != held
        found = engine.stats.snapshot()  # counted and explained like a fetched piece
        assert (found["bytes"], found["finished"], found["started"]) == (22, 1, 0) and engine.recent[-1]["digest"] == digest
        cache.adopt_local(held, digest, "bob")  # there already: only the right to read is added
        assert cache.may_read("bob", digest)
        for answer in (None, OSError("gone")):  # compressed, or vanished: the ordinary way
            source.answer = answer
            assert service._take_local(digest, 22) is False
        other = tmp_path / "damaged"
        other.write_bytes(b"not what the name says")
        with pytest.raises(DriverError, match="does not match"):
            cache.adopt_local(other, "0" * 64, "alice")
        assert not list((cache.root / "objects").rglob("*.in.*")) and other.exists()
    finally:
        engine.close()
        cache.close()


def test_blocks_are_retried_counted_and_rate_limited(setup):
    source, service, data, oid, lid, lsize = setup
    taken: list[int] = []
    service.engine.limiter.acquire = lambda size, cancel=None: taken.append(size) or True
    before = service.engine.stats.snapshot()
    source.script[oid] = [("fail", "unavailable_offline")]
    assert RangedReader(service, source).read(oid, len(data), 2000, 1000, lid, lsize) == data[2000:3000]
    after = service.engine.stats.snapshot()
    assert after["retries"] == before["retries"] + 1 and after["bytes"] - before["bytes"] == lsize + B
    assert sum(taken) == lsize + B


def test_a_block_that_stays_unavailable_is_reported(setup):
    source, service, data, oid, lid, lsize = setup
    reader = RangedReader(service, source)
    reader.read(oid, len(data), 0, 1, lid, lsize)
    source.script[oid] = [("fail", "unavailable_offline")] * 20
    with pytest.raises(StorageError):
        reader.read(oid, len(data), 5000, 10, lid, lsize)


def test_reading_from_the_start_on_fetches_the_whole_object_once(setup):
    source, service, data, oid, lid, lsize = setup
    reader = RangedReader(service, source)
    assert reader.read(oid, len(data), 0, B, lid, lsize) == data[:B]  # the first block alone: a header, say
    assert not service.cache.may_read("alice", oid)
    assert reader.read(oid, len(data), B, B, lid, lsize) == data[B:2 * B]  # the second: the file is being read through
    assert service.cache.may_read("alice", oid)
    assert reader.read(oid, len(data), 9 * B, 2 * B, lid, lsize) == data[9 * B:11 * B]


def test_reading_further_in_does_not_fetch_the_whole_object(setup):
    source, service, data, oid, lid, lsize = setup
    reader = RangedReader(service, source)
    assert reader.read(oid, len(data), 8 * B, 2 * B, lid, lsize) == data[8 * B:10 * B]
    assert reader.read(oid, len(data), 0, B, lid, lsize) == data[:B]
    assert not service.cache.may_read("alice", oid)

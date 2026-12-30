"""Cache and engine together."""
from __future__ import annotations

import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")


@pytest.fixture
def parts(tmp_path):
    source = FaultySource()
    cache = Cache(tmp_path / "cache", budget_bytes=100_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    yield source, cache, engine
    engine.close()
    cache.close()


def test_a_miss_downloads_verifies_adopts_and_leases(parts):
    source, cache, engine = parts
    data = b"model" * 500
    digest = source.add(data)
    service = ObjectService(cache, engine, "alice")
    with service.get(digest, len(data)) as lease:
        assert lease.path.read_bytes() == data
    assert len(source.reads) == 1 and not (cache.partial_dir() / digest).exists()
    with service.get(digest, len(data)):
        pass
    assert len(source.reads) == 1  # the second read comes from the cache


def test_another_scope_does_not_get_the_bytes_without_proving_its_right(parts):
    source, cache, engine = parts
    data = b"shared" * 300
    digest = source.add(data)
    ObjectService(cache, engine, "alice").get(digest, len(data)).close()
    bob = ObjectService(cache, engine, "bob")
    assert cache.open("bob", digest) is None
    bob.get(digest, len(data)).close()  # bob's own download with bob's credential is the proof
    assert len(source.reads) == 2 and cache.may_read("bob", digest)


def test_know_grants_what_is_already_cached_without_a_download(parts):
    source, cache, engine = parts
    data = b"known" * 300
    digest = source.add(data)
    ObjectService(cache, engine, "alice").get(digest, len(data)).close()
    carol = ObjectService(cache, engine, "carol")
    assert carol.know(digest) is True and carol.know("f" * 64) is False
    carol.get(digest, len(data)).close()
    assert len(source.reads) == 1


def test_warming_fills_the_cache_in_the_background_and_skips_what_is_there(parts):
    source, cache, engine = parts
    blobs = {source.add(bytes([k]) * 2000): 2000 for k in range(1, 4)}
    service = ObjectService(cache, engine, "alice")
    first = next(iter(blobs))
    service.get(first, 2000).close()
    futures = service.warm(blobs)
    assert len(futures) == 2
    assert {f.result(5) for f in futures} == set(blobs) - {first}
    assert all(cache.may_read("alice", d) for d in blobs)


def test_a_failed_warm_download_reports_through_its_future(parts):
    source, cache, engine = parts
    digest = source.add(b"w" * 1000)
    source.script[digest] = [("fail", "auth_failed")]
    (future,) = ObjectService(cache, engine, "alice").warm({digest: 1000})
    with pytest.raises(Exception) as caught:
        future.result(5)
    assert getattr(caught.value, "reason", "") == "auth_failed"


def test_the_engine_must_write_into_the_cache_partial_folder(parts, tmp_path):
    source, cache, _ = parts
    other = Engine(source, tmp_path / "elsewhere")
    with pytest.raises(DriverError):
        ObjectService(cache, other, "alice")
    other.close()


def test_a_lease_that_cannot_be_read_back_is_an_error(parts, monkeypatch):
    source, cache, engine = parts
    digest = source.add(b"x" * 500)
    service = ObjectService(cache, engine, "alice")
    monkeypatch.setattr(cache, "open", lambda scope, d: None)
    with pytest.raises(DriverError) as caught:
        service.get(digest, 500)
    assert caught.value.reason == "integrity_failed"


def test_reads_cut_at_the_end_and_small_pieces_stay_in_memory(parts):
    from av_driver.cache.memory import MemoryCache

    source, cache, engine = parts
    data = bytes(range(200))
    digest = source.add(data)
    memory = MemoryCache(10_000)
    service = ObjectService(cache, engine, "alice", memory)
    assert service.read(digest, 200, 10, 5) == data[10:15]
    assert service.read(digest, 200, 190, 50) == data[190:] and service.read(digest, 200, -5, 3) == data[:3]
    assert service.read(digest, 200, 0, -1) == b"" and memory.hits >= 2
    cache.revoke("alice")
    assert memory.get(digest) is not None  # still in memory, but a revoked scope is not served from it
    cache.grant("alice", digest)


def test_a_revoked_scope_is_not_served_from_memory(parts):
    from av_driver.cache.memory import MemoryCache

    source, cache, engine = parts
    digest = source.add(b"q" * 100)
    service = ObjectService(cache, engine, "alice", MemoryCache(10_000))
    service.read(digest, 100, 0, 10)
    cache.revoke("alice")
    assert service.read(digest, 100, 0, 10) == b"q" * 10 and len(source.reads) == 2  # had to prove its right again


def test_large_pieces_are_read_from_the_file_without_being_held(parts):
    from av_driver.cache.memory import MAX_PIECE, MemoryCache

    source, cache, engine = parts
    big = bytes(range(256)) * ((MAX_PIECE + 5000) // 256 + 1)
    digest = source.add(big)
    cache.budget = len(big) * 2
    memory = MemoryCache(1 << 30)
    service = ObjectService(cache, engine, "alice", memory)
    assert service.read(digest, len(big), 70_000, 100) == big[70_000:70_100] and memory.used == 0
    plain = ObjectService(cache, engine, "alice")  # no memory cache at all
    assert plain.read(digest, len(big), 5, 5) == big[5:10]


def test_readers_that_miss_together_take_a_local_piece_once(parts, tmp_path):
    source, cache, engine = parts
    service = ObjectService(cache, engine, "alice")
    data = b"local" * 1000
    digest = hashlib.sha256(data).hexdigest()
    (tmp_path / "raw").write_bytes(data)
    entered, go, asked = threading.Event(), threading.Event(), []

    def raw_path_or_none(_digest):
        asked.append(_digest)
        entered.set()
        assert go.wait(10)
        return tmp_path / "raw"

    source.raw_path_or_none = raw_path_or_none
    with ThreadPoolExecutor(4) as pool:
        leases = [pool.submit(service.get, digest, len(data))]
        assert entered.wait(10)
        leases += [pool.submit(service.get, digest, len(data)) for _ in range(3)]
        while service.misses < 4:  # every reader has found the cache empty
            time.sleep(0.01)
        go.set()
        for future in leases:
            with future.result(10) as lease:
                assert lease.path.read_bytes() == data
    assert asked == [digest] and engine.stats.snapshot()["bytes"] == len(data)

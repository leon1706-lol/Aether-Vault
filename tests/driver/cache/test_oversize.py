"""An object larger than the whole cache is still served, from a temporary file that goes away."""
from __future__ import annotations

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource

DATA = bytes(range(256)) * 20  # 5,120 bytes against a budget of 1,000


@pytest.fixture
def area(tmp_path):
    source = FaultySource()
    digest = source.add(DATA)
    cache = Cache(tmp_path / "cache", budget_bytes=1_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "me")
    yield cache, service, source, digest
    service.close()
    engine.close()
    cache.close()


def test_it_is_read_and_downloaded_once_and_never_counted(area):
    cache, service, source, digest = area
    assert service.read(digest, len(DATA), 5, 10) == DATA[5:15]
    assert service.read(digest, len(DATA), 5_000, 500) == DATA[5_000:]
    assert len(source.reads) == 1 and cache.used() == 0 and service.hits == 1
    with service.get(digest, len(DATA)) as held:
        assert held.path.read_bytes() == DATA
    assert service.warm({digest: len(DATA)}) == []
    service.close()
    assert not list(cache.partial_dir().glob("*.own-*"))


def test_without_room_on_the_disk_it_says_so(area):
    cache, service, _, digest = area
    cache.min_free = 1 << 62
    with pytest.raises(DriverError, match="no room on disk"):
        service.read(digest, len(DATA), 0, 1)


def test_a_failed_transfer_is_passed_on(area):
    _, service, source, digest = area
    source.script[digest] = [("fail", "not_found")]
    with pytest.raises((StorageError, DriverError)):
        service.get(digest, len(DATA), timeout=20)

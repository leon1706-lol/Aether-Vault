"""A local repository gets the pieces it lacks, from the verified cache."""
from __future__ import annotations

import pytest

from av_driver.cache.hydrate import hydrate_local
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_sdk.storage import StorageError
from av_driver.io.engine import Engine
from av_sdk.storage import LocalObjects
from tests.driver.io.faultsource import FaultySource


def test_missing_pieces_arrive_verified_and_existing_ones_stay(tmp_path):
    source = FaultySource()
    cache = Cache(tmp_path / "cache", budget_bytes=100_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "local:me")
    local = LocalObjects(tmp_path / "repo")
    a, b = b"first" * 100, b"second" * 100
    da, db = source.add(a), source.add(b)
    local.local_path(da).parent.mkdir(parents=True)
    local.local_path(da).write_bytes(b"already here, left alone")
    assert hydrate_local(local, service, {da: len(a), db: len(b)}) == {"present": 1, "added": 1}
    assert local.local_path(da).read_bytes() == b"already here, left alone" and local.local_path(db).read_bytes() == b
    assert not [p for p in local.local_path(db).parent.iterdir() if ".tmp" in p.name]
    wrong = source.add(a + b)
    source.script[wrong] = ["bad", "bad"]  # the engine retries a damaged download once from the start
    with pytest.raises(StorageError):
        hydrate_local(local, service, {wrong: len(a + b)})
    assert not local.local_path(wrong).exists() and not [p for p in local.local_path(wrong).parent.iterdir() if ".tmp" in p.name]
    engine.close()
    cache.close()

"""Threat: wrong bytes arrive, or cached bytes are changed afterwards."""
from __future__ import annotations

import hashlib
import os

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.io.engine import Engine
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource

DATA = bytes(range(256)) * 100
DIGEST = hashlib.sha256(DATA).hexdigest()


def test_wrong_bytes_from_the_source_are_never_kept(tmp_path):
    source = FaultySource()
    source.add(DATA)
    source.script[DIGEST] = ["bad", "bad", "bad"]
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    engine = Engine(source, cache.partial_dir(), sleep=lambda _: None)
    try:
        with pytest.raises(StorageError) as caught:
            ObjectService(cache, engine, "a").read(DIGEST, len(DATA), 0, 10)
        assert caught.value.code == "integrity_failed" and not cache.path_of(DIGEST).exists()
    finally:
        engine.close()
        cache.close()


def test_a_cached_file_that_was_changed_is_set_aside_not_served(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    try:
        source = tmp_path / "in"
        source.write_bytes(DATA)
        stored = cache.adopt(source, DIGEST, "a")
        os.chmod(stored, 0o600)
        before = stored.stat().st_mtime_ns
        stored.write_bytes(b"x" + DATA[1:])
        os.utime(stored, ns=(before + 10**9, before + 10**9))  # a checked file is looked at again when its date or size moved
        assert cache.open("a", DIGEST) is None
        assert not stored.exists() and cache.stats()["quarantined"] == 1
    finally:
        cache.close()

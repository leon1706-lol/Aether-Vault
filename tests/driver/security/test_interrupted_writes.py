"""Threat: a download or a save stops half way and the half is taken for the whole."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.core.files import atomic_write_json
from av_driver.io.engine import Engine
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource

DATA = bytes(range(256)) * 1000
DIGEST = hashlib.sha256(DATA).hexdigest()


def test_a_download_that_breaks_off_leaves_no_file_under_the_objects_name(tmp_path):
    source = FaultySource()
    source.add(DATA)
    source.script[DIGEST] = [("cut", 1000, "unavailable_offline")] * 20
    engine = Engine(source, tmp_path, sleep=lambda _: None)
    try:
        with pytest.raises(StorageError):
            engine.submit(DIGEST, len(DATA)).result(30)
        assert not (tmp_path / DIGEST).exists()
        source.script[DIGEST] = []
        assert engine.submit(DIGEST, len(DATA)).result(30).read_bytes() == DATA
    finally:
        engine.close()


def test_a_settings_write_that_fails_leaves_the_old_file(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    atomic_write_json(target, {"version": 1})
    before = target.read_bytes()
    with pytest.raises(TypeError):
        atomic_write_json(target, {"version": object()})
    assert target.read_bytes() == before

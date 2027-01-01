"""`av_core.hashing`: the digest of a file, with and without the C++ core."""
from __future__ import annotations

import hashlib
import sys
import types

import pytest

from av_core import hashing

PAYLOAD = bytes(range(256)) * 9000  # more than two blocks


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(PAYLOAD)
    return path


def test_the_digest_matches_hashlib_with_and_without_the_core(file, monkeypatch):
    expected = hashlib.sha256(PAYLOAD).hexdigest()
    assert hashing.sha256_file(file) == hashing.sha256_python(file) == expected
    monkeypatch.setitem(sys.modules, "aether_core", None)  # importing it fails
    assert hashing.sha256_file(file) == expected


def test_a_core_that_fails_is_not_trusted(file, monkeypatch):
    broken = types.SimpleNamespace(hash_file=lambda path: (_ for _ in ()).throw(RuntimeError("no")))
    monkeypatch.setitem(sys.modules, "aether_core", broken)
    assert hashing.sha256_file(file) == hashlib.sha256(PAYLOAD).hexdigest()
    with pytest.raises(OSError):
        hashing.sha256_file(file.with_name("missing"))


def test_between_is_called_for_every_block_and_can_stop(file):
    calls = []
    assert hashing.sha256_file(file, between=lambda: calls.append(1)) == hashlib.sha256(PAYLOAD).hexdigest()
    assert len(calls) == -(-len(PAYLOAD) // hashing.BLOCK)

    def stop():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        hashing.sha256_file(file, between=stop)

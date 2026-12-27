"""Hot copies: built only when wanted, verified before use, never the last copy."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.cache.hot import HotCopies
from av_driver.cache.store import Cache
from tests.driver.cache.test_store import make_file


@pytest.fixture
def parts(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=100_000)
    pieces, whole = [], b""
    for i, data in enumerate((b"alpha" * 40, b"beta" * 50, b"gamma" * 30)):
        path, digest = make_file(tmp_path, data, f"p{i}")
        cache.adopt(path, digest, "me")
        pieces.append((digest, len(data)))
        whole += data
    yield cache, pieces, hashlib.sha256(whole).hexdigest(), whole
    cache.close()


def test_a_copy_needs_the_profile_and_two_full_reads(parts):
    cache, pieces, file_hash, whole = parts
    off = HotCopies(cache, "me", enabled=False)
    off.note_full_read(file_hash), off.note_full_read(file_hash)
    assert off.build(file_hash, pieces) is None
    hot = HotCopies(cache, "me", enabled=True)
    hot.note_full_read(file_hash)
    assert hot.build(file_hash, pieces) is None and hot.path(file_hash) is None
    hot.note_full_read(file_hash)
    path = hot.build(file_hash, pieces)
    assert path is not None and path.read_bytes() == whole and hot.path(file_hash) == path
    assert hot.build(file_hash, pieces) == path and hot.bytes_used() == len(whole)


def test_a_copy_that_does_not_hash_to_the_file_is_never_published(parts):
    cache, pieces, file_hash, _whole = parts
    hot = HotCopies(cache, "me", enabled=True)
    wrong = hashlib.sha256(b"other").hexdigest()
    hot.note_full_read(wrong), hot.note_full_read(wrong)
    assert hot.build(wrong, pieces) is None and hot.path(wrong) is None
    assert not list(hot.dir.iterdir())  # the half-built file is cleaned up


def test_a_scope_that_may_not_read_a_piece_gets_no_copy(parts):
    cache, pieces, file_hash, _whole = parts
    hot = HotCopies(cache, "stranger", enabled=True)
    hot.note_full_read(file_hash), hot.note_full_read(file_hash)
    assert hot.build(file_hash, pieces) is None


def test_the_budget_counts_copies(parts):
    cache, pieces, file_hash, whole = parts
    cache.budget = cache.used() + len(whole) - 1
    hot = HotCopies(cache, "me", enabled=True)
    hot.note_full_read(file_hash), hot.note_full_read(file_hash)
    assert hot.build(file_hash, pieces) is None


def test_removal_never_takes_the_last_copy(parts):
    cache, pieces, file_hash, _whole = parts
    hot = HotCopies(cache, "me", enabled=True)
    hot.note_full_read(file_hash), hot.note_full_read(file_hash)
    assert hot.build(file_hash, pieces) is not None
    assert not hot.drop(file_hash, 0) and hot.path(file_hash) is not None
    assert hot.drop(file_hash, len(pieces)) and hot.path(file_hash) is None
    assert not hot.drop(file_hash, len(pieces))  # nothing left to drop
    hot.note_full_read(file_hash)
    hot.build(file_hash, pieces)
    (hot.dir / "x.part").write_bytes(b"1")
    assert hot.drop_all() == 1 and not list(hot.dir.iterdir())

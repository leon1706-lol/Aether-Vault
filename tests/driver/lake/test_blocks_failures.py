"""Blocks of a source file when the source or the cache does not give what was listed."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.lake import blocks as blocks_mod
from av_driver.lake.blocks import Blocks


class Source:
    def __init__(self, data: bytes):
        self.data, self.fail = data, False

    def read(self, path, version, offset, length):
        if self.fail:
            raise OSError("gone")
        return self.data[offset:offset + length]


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(blocks_mod, "BLOCK", 4)
    made = []

    def build(source, **more):
        cache = Cache(tmp_path / f"cache{len(made)}", budget_bytes=1 << 20)
        found = Blocks(source, cache, "s", tmp_path / f"state{len(made)}", errors=OSError, **more)
        made.append((found, cache))
        return found

    yield build
    for found, cache in made:
        found.close()
        cache.close()


def test_offline_short_and_failing_reads(make):
    with pytest.raises(DriverError) as caught:
        make(Source(b"abcd"), offline=True).read("f", "v", 4, 0, 4)
    assert caught.value.reason == "unavailable_offline"
    with pytest.raises(DriverError, match="changed in the source"):
        make(Source(b"ab")).read("f", "v", 4, 0, 4)


def test_a_file_is_complete_only_with_every_block(make):
    found = make(Source(b"abcdefgh"))
    assert not found.complete("f", "v", 8)
    found.read("f", "v", 8, 0, 4)
    assert not found.complete("f", "v", 8)
    found.read("f", "v", 8, 4, 4)
    assert found.complete("f", "v", 8) and found.waiting() == 0


def test_a_file_that_differs_from_its_first_download_is_refused(make):
    source = Source(b"abcdefgh")
    found = make(source)
    assert found.read("f", "v", 8, 0, 8) == b"abcdefgh"
    found.cache.evict(0)
    found._index.execute("DELETE FROM blocks")
    source.data = b"abcdEFGH"
    with pytest.raises(DriverError, match="not what it was"):
        found.read("f", "v", 8, 0, 8)


def test_a_record_without_checked_blocks_still_checks_the_whole_file(make):
    """What a cache written by 1.0.0 holds: the file's hash and no list of checked blocks."""
    source = Source(b"abcdefgh")
    found = make(source)
    found.read("f", "v", 8, 0, 8)
    found.cache.evict(0)
    found._index.execute("DELETE FROM blocks")
    found._index.execute("DELETE FROM verified")
    source.data = b"abcdEFGH"
    with pytest.raises(DriverError, match="not what it was"):
        found.read("f", "v", 8, 0, 8)
    assert found._index.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 0
    source.data = b"abcdefgh"
    assert found.read("f", "v", 8, 0, 8) == b"abcdefgh"


def test_a_block_that_changes_before_the_file_is_complete_is_refused(make):
    source = Source(b"abcdefgh")
    found = make(source)
    found.read("f", "v", 8, 0, 4)
    found.cache.evict(0)
    source.data = b"ABCDefgh"
    with pytest.raises(DriverError, match="not what it was"):
        found.read("f", "v", 8, 0, 4)


def test_reading_ahead_leaves_errors_to_the_read_that_needs_the_block(make):
    source = Source(b"x" * 40)
    found = make(source, ahead=3)
    source.fail = True
    found._fetch_ahead("f", "v", 40, 0)
    found._pool.shutdown(wait=True)
    assert found.waiting() == 0


def test_a_block_read_in_parts_is_opened_once_and_only_a_few_stay_open(make, monkeypatch):
    monkeypatch.setattr(blocks_mod, "KEPT_OPEN", 2)
    found = make(Source(b"abcdefghijkl"))
    assert found.read("f", "v", 12, 0, 12) == b"abcdefghijkl"
    assert found.read("f", "v", 12, 4, 8) == b"efghijkl"  # read from the cache: those two blocks are open now
    opened = []
    real = found.cache.open
    monkeypatch.setattr(found.cache, "open", lambda scope, digest: opened.append(digest) or real(scope, digest))
    assert [found.read("f", "v", 12, at, 1) for at in (8, 9, 10, 11)] == [b"i", b"j", b"k", b"l"]
    assert opened == [] and len(found._open) == 2  # the last two blocks were open already
    assert found.read("f", "v", 12, 0, 1) == b"a" and len(opened) == 1 and len(found._open) == 2
    assert found.read("f", "v", 12, 1, 1) == b"b" and len(opened) == 1


def test_a_cache_that_checks_every_read_keeps_nothing_open(make):
    found = make(Source(b"abcdefgh"))
    found.cache.verify = "always"
    assert found.read("f", "v", 8, 0, 8) == b"abcdefgh" and found.read("f", "v", 8, 2, 2) == b"cd"
    assert not found._open


def test_a_block_opened_twice_at_once_keeps_one_and_closes_the_other(make, monkeypatch):
    found = make(Source(b"abcd"))
    assert found.read("f", "v", 4, 0, 4) == b"abcd"
    other = type("Closed", (), {"closed": 0, "close": lambda self: setattr(type(self), "closed", type(self).closed + 1)})
    real = found.cache.open

    def meanwhile(scope, digest):  # another thread opens the same block while this one does
        lease = real(scope, digest)
        found._open[("f", "v", 0)] = (digest, other(), other())
        return lease

    monkeypatch.setattr(found.cache, "open", meanwhile)
    found._open.clear()
    assert found.read("f", "v", 4, 0, 4) == b"abcd" and other.closed == 2 and len(found._open) == 1


def test_a_file_that_differs_from_the_hash_the_source_declares_is_refused(make):
    class Declaring(Source):
        declared: str | None = hashlib.sha256(b"abcdefgh").hexdigest()

        def content_hash(self, path, version):
            return self.declared

    assert make(Declaring(b"abcdefgh")).read("f", "v", 8, 0, 8) == b"abcdefgh"
    unknown = Declaring(b"changed!")
    unknown.declared = None
    assert make(unknown).read("f", "v", 8, 0, 8) == b"changed!"
    wrong = make(Declaring(b"changed!"))
    with pytest.raises(DriverError) as caught:
        wrong.read("f", "v", 8, 0, 8)
    assert caught.value.reason == "integrity_failed" and not wrong.complete("f", "v", 8)
    assert wrong.recorded("f", "v") is None

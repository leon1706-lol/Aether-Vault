"""Blocks of a source file when the source or the cache does not give what was listed."""
from __future__ import annotations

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


def test_reading_ahead_leaves_errors_to_the_read_that_needs_the_block(make):
    source = Source(b"x" * 40)
    found = make(source, ahead=3)
    source.fail = True
    found._fetch_ahead("f", "v", 40, 0)
    found._pool.shutdown(wait=True)
    assert found.waiting() == 0

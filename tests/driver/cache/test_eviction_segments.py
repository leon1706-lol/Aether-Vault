"""The two segments of the cache: entries read again keep to their share, the expected ones go last, and an index of
Driver 1.0 gets the new column."""
import importlib.util
import sqlite3
import types
from pathlib import Path

import pytest

from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.rules import admission
from tests.driver.cache.test_store import Clock, put

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "driver_eviction_traces.py"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cache(tmp_path, clock):
    made = Cache(tmp_path / "cache", budget_bytes=100_000, clock=clock)
    yield made
    made.close()


def read(cache, digest, clock):
    clock.now += 1
    with cache.open("a", digest):
        pass
    cache._flush()


def filled(cache, tmp_path, clock, count, reads):
    found = []
    for number in range(count):
        digest = put(cache, tmp_path, bytes([65 + number + len(found)]) * 1000 + str((number, reads, count)).encode())
        for _time in range(reads):
            read(cache, digest, clock)
        found.append(digest)
    return found


def test_the_oldest_read_again_go_back_among_the_read_once(cache, tmp_path, clock):
    again = filled(cache, tmp_path, clock, 9, 2)  # nine of about 1,000 bytes; the share of 8,000 holds seven
    once = filled(cache, tmp_path, clock, 1, 1)
    cache.budget, clock.now = 10_000, clock.now + 1
    gone = cache.evict(cache.used() - 1)
    assert gone == once, "what was read once goes before what was just moved back"
    assert cache.evict(cache.used() - 1) == again[:1]
    read(cache, again[1], clock)  # one more read brings it back
    assert cache.evict(cache.used() - 1) == [again[2]]


def test_without_the_cap_nothing_moves(cache, tmp_path, clock):
    again = filled(cache, tmp_path, clock, 3, 2)
    once = filled(cache, tmp_path, clock, 2, 1)
    assert cache.evict(cache.used() - 1) == once[:1]
    assert cache.evict(0) == [once[1], *again]


def test_what_is_expected_goes_last_for_ten_minutes(cache, tmp_path, clock):
    first, second = filled(cache, tmp_path, clock, 2, 1)
    cache.expect([first])
    expected_until = clock.now + 10 * 60
    assert cache.evict(cache.used() - 1) == [second]
    third, fourth = put(cache, tmp_path, b"c" * 1000), put(cache, tmp_path, b"d" * 1000)
    read(cache, third, clock)
    read(cache, fourth, clock)
    clock.now = expected_until - 0.5
    assert cache.evict(cache.used() - 1) == [third], "still expected just inside ten minutes"
    clock.now = expected_until + 0.5
    assert cache.evict(cache.used() - 1) == [first] and fourth != first


def test_reading_ahead_marks_what_it_asks_for(cache):
    engine = types.SimpleNamespace(dest_dir=cache.partial_dir(), source=None)  # nothing is missing from the requests
    service = ObjectService(cache, engine, "a")
    service.warm({}, admission.READAHEAD)
    cache.expect(["a" * 64])
    service.warm({}, admission.WARM)
    assert set(cache._expected) == {"a" * 64}


def test_an_index_of_the_first_release_gets_the_column(tmp_path, clock):
    root = tmp_path / "old"
    Cache(root, budget_bytes=1000, clock=clock).close()
    with sqlite3.connect(root / "index.sqlite") as database:
        database.execute("alter table objects drop column demoted")
    opened = Cache(root, budget_bytes=1000, clock=clock)
    try:
        assert opened.evict(0) == []
        assert "demoted" in {row[1] for row in opened._db.execute("pragma table_info(objects)").fetchall()}
    finally:
        opened.close()


def test_no_recorded_trace_is_answered_worse_than_before():
    spec = importlib.util.spec_from_file_location("driver_eviction_traces", SCRIPT)
    traces = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(traces)
    found = traces.rates()
    assert all(two >= one for one, two in found.values()), found
    assert found["moving_work"][1] > found["moving_work"][0]
    assert traces.main() == 0

"""Fetching ahead: what is asked for follows how the file is read and the pattern of the workload, and nothing else changes."""
from __future__ import annotations

import os
import time

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.core import workloads
from av_driver.errors import DriverError
from av_driver.fs.manager import MountManager
from av_driver.fs.readahead import ReadAhead
from av_sdk import storage

from .test_manager import FakeAdapter, big, commit_all, home, read_file, repo, spec  # noqa: F401


class Service:
    def __init__(self):
        self.asked: list[list[str]] = []
        self.passed: list[str] = []
        self.cache = self

    def set_priority(self, digest, priority):
        self.passed.append(digest)

    def warm(self, pieces, cls):
        self.asked.append(sorted(pieces))


def entry(path, count=6, size=10):
    pieces = tuple(storage.Piece(f"{path}-{i}", i * size, size) for i in range(count))
    return storage.FileEntry(path, count * size, "h", "", "chunks", pieces)


def make(budget=30, pattern=None, shards=None):
    snapshot = storage.Snapshot("c" * 64, "main", 0.0, {p: entry(p, 2) for p in ("d/a.tar", "d/b.tar", "d/c.tar", "d/x.txt")})
    service = Service()
    return ReadAhead(snapshot, service, budget, pattern, shards), service, snapshot


def test_without_a_pattern_it_waits_for_two_reads_in_a_row_and_stays_in_the_window():
    ahead, service, _ = make(budget=100)
    file = entry("f")
    ahead.observe(file, 0, 10)
    assert service.asked == []
    ahead.observe(file, 10, 10)  # 20 bytes read in order: 20 bytes ahead
    assert service.asked == [["f-2", "f-3"]]
    ahead.observe(file, 40, 10)  # a jump starts over
    assert len(service.asked) == 1
    ahead.observe(file, 0, 0)
    assert len(service.asked) == 1


def test_sequential_reads_ahead_at_once_and_lets_go_of_what_was_passed():
    ahead, service, _ = make(budget=20, pattern="sequential")
    file = entry("f")
    ahead.observe(file, 0, 10)
    assert service.asked == [["f-1", "f-2"]]
    ahead.observe(file, 10, 25)
    assert service.asked[-1] == ["f-4", "f-5"] and service.passed == ["f-0", "f-1", "f-2"][:2]


def test_random_and_no_budget_fetch_nothing():
    for ahead, service, _ in (make(pattern="random"), make(budget=0, pattern="sequential")):
        ahead.observe(entry("f"), 0, 10)
        ahead.observe(entry("f"), 10, 10)
        assert service.asked == []


def test_shards_bring_the_next_shard():
    ahead, service, snapshot = make(budget=1000, pattern="shard")
    ahead.observe(snapshot.files["d/a.tar"], 0, 5)
    assert service.asked == [["d/a.tar-1", "d/b.tar-0", "d/b.tar-1"]]
    ahead.observe(snapshot.files["d/a.tar"], 5, 5)  # the next shard is asked for once
    assert len(service.asked) == 1
    ahead.observe(snapshot.files["d/c.tar"], 0, 20)  # the last one has nothing after it
    assert len(service.asked) == 1
    chosen, other, snapshot = make(budget=1000, pattern="shard", shards="d/[ac].tar")
    chosen.observe(snapshot.files["d/a.tar"], 0, 20)
    assert other.asked == [["d/c.tar-0", "d/c.tar-1"]]


def test_a_closing_mount_is_not_an_error():
    ahead, service, _ = make(pattern="sequential")

    def closed(pieces, cls):
        raise DriverError("switched_off", "closed")

    service.warm = closed
    ahead.observe(entry("f"), 0, 10)


def test_a_mount_fetches_the_next_shard_of_its_workload_and_can_be_told_otherwise(home, repo):  # noqa: F811
    (repo / "data").mkdir()
    for name in ("s1.bin", "s2.bin"):
        (repo / "data" / name).write_bytes(os.urandom(100_000))
    commit_all(repo, "shards", "data")
    workloads.register("train", pattern="shard", shards="data/*.bin")
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo, workload="train"))
    host = adapter.hosts[record["path"]]
    mounted = manager._find("m")
    assert host.readahead.pattern == "shard" and mounted.predicted == []
    folder = host.lookup(1, "data")
    handle = host.open(host.lookup(folder, "s1.bin"))
    host.read(handle, 0, 1000)
    host.release(handle)
    second = host.snapshot.files["data/s2.bin"].pieces[0].digest
    for _ in range(200):
        if mounted.cache.path_of(second).is_file():
            break
        time.sleep(0.02)
    assert mounted.cache.path_of(second).is_file()
    assert manager.hint("m", "random")["pattern"] == "random" and host.readahead.pattern == "random"
    with pytest.raises(DriverError, match="one of"):
        manager.hint("m", "sideways")
    host.readahead = None
    with pytest.raises(DriverError, match="does not fetch ahead"):
        manager.hint("m", "shard")
    manager.unmount("m")


def test_workload_train_sets_the_pattern_and_keeps_the_limits(home):  # noqa: F811
    def av(*args, code=0):
        result = CliRunner().invoke(main.cli, ["driver", "workload", *args])
        assert result.exit_code == code, (result.output, result.exception)
        return result.output

    assert "random" in av("train", "one", "--pattern", "random", "--seed", "7")
    av("register", "two", "--cache-gb", "2")
    text = av("train", "two", "--pattern", "shard", "--shards", "d/*.tar")
    assert "cache 2.0 GiB" in text and "shards d/*.tar" in text
    assert workloads.get("one")["seed"] == 7
    av("train", "one", "--pattern", "random", "--shards", "x" * 201, code=15)
    for bad in ({"seed": -1}, {"seed": True}, {"shards": ""}):
        with pytest.raises(DriverError):
            workloads.register("three", **bad)


def test_a_sequential_reader_marks_each_passed_piece_once():
    ahead, service, _ = make(budget=30, pattern="sequential")
    file = entry("f", 40)
    for at in range(0, 400, 5):  # two reads for every piece
        ahead.observe(file, at, 5)
    assert service.passed == [f"f-{i}" for i in range(38)]
    for at in range(0, 100, 10):  # a second pass from the start marks them again, once
        ahead.observe(file, at, 10)
    assert service.passed[38:] == [f"f-{i}" for i in range(8)]


def test_the_collector_pauses_once_for_mounts_that_overlap_and_comes_back():
    import gc

    from av_driver.fs.tree import without_collecting

    assert gc.isenabled()
    with without_collecting():
        with without_collecting():
            assert not gc.isenabled()
        assert not gc.isenabled()  # the other mount is still building
    assert gc.isenabled()
    gc.disable()
    try:
        with without_collecting():
            pass
        assert not gc.isenabled()  # whoever had switched it off keeps it off
    finally:
        gc.enable()

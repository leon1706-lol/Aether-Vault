"""Topology, worker pools and measured choices: parsed from recorded answers, chosen by the proven rule, used by the cache."""
from __future__ import annotations

import hashlib
import json
import os
import struct

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.cache.store import Cache
from av_driver.compute import pools as pools_mod
from av_driver.compute import topology as topo
from av_driver.errors import DriverError
from av_driver.tune import jobs, select
from av_sdk import storage


def cache_record(level: int, size: int, mask: int, group: int = 0, relation: int = topo.RELATION_CACHE) -> bytes:
    body = struct.pack("<BBHII18xH", level, 16, 64, size, 0, 1) + struct.pack("<QH6x", mask, group)
    return struct.pack("<II", relation, 8 + len(body)) + body


def test_windows_cache_records_give_the_level_three_groups():
    data = (cache_record(1, 32 << 10, 0b11) + cache_record(3, 96 << 20, 0b1111) + cache_record(3, 32 << 20, 0b1111 << 4)
            + cache_record(3, 8 << 20, 0b1, group=1) + cache_record(3, 1, 1, relation=0))
    assert topo.parse_windows_caches(data) == [((0, 1, 2, 3), 96 << 20), ((4, 5, 6, 7), 32 << 20), ((64,), 8 << 20)]
    assert topo.parse_windows_caches(struct.pack("<II", 2, 0) + bytes(48)) == []


def test_linux_layout_quota_and_the_big_cache(tmp_path):
    for cpu, shared, size in ((0, "0-1", "96M"), (1, "0-1", "96M"), (2, "2-3", "32768K"), (3, "bad", "x")):
        index = tmp_path / "cpu" / f"cpu{cpu}" / "cache" / "index3"
        index.mkdir(parents=True)
        (index / "shared_cpu_list").write_text(shared)
        (index / "size").write_text(size)
    node = tmp_path / "node" / "node0"
    node.mkdir(parents=True)
    (node / "cpulist").write_text("0-3\n")
    assert topo._linux_caches(tmp_path) == [((0, 1), 96 << 20), ((2, 3), 32 << 20)]
    assert topo._linux_nodes(tmp_path) == ((0, 1, 2, 3),)
    assert topo.parse_cpu_list("0-2,8, x, 4-") == (0, 1, 2, 8, 4)
    assert [topo.quota_of(t) for t in ("max 100000", "200000 100000", "150000 100000", "1 0", "")] == [0, 2, 2, 0, 0]
    assert topo.Topology((0,), groups=((0,), (1,)), cache_mb=(96, 32)).big == 0
    assert topo.Topology((0,), groups=((0,), (1,)), cache_mb=(32, 32)).big == -1
    found = topo.detect(tmp_path, tmp_path / "missing")
    assert found.allowed and found.quota == 0 and found.to_dict()["big"] in (-1, 0, 1)


def test_pools_follow_the_plan_and_shrink_when_busy():
    layout = topo.Topology(tuple(range(16)), groups=(tuple(range(8)), tuple(range(8, 16))), cache_mb=(96, 32))
    pools = pools_mod.Pools(layout, 8, pin=True, memory=lambda: 8000.0)
    try:
        assert pools.sizes == {"hash": 8, "decode": 4, "disk": 4}
        assert pools.submit("hash", lambda a, b: a + b, 1, 2).result(10) == 3
        pools.resize(True)
        assert pools.sizes == {"hash": 4, "decode": 2, "disk": 4}
        assert pools.submit("decode", lambda: "ok").result(10) == "ok"
    finally:
        pools.shutdown()
    short = pools_mod.Pools(layout, 8, memory=lambda: 100.0)
    assert short.sizes["hash"] == 4
    short.shutdown()
    assert not pools_mod.low_memory(None)


def job(name: str, rates: list[tuple[str, bytes, float]]) -> jobs.Job:
    return jobs.Job(name, name, tuple(jobs.Candidate(n, lambda r=result: r, int(speed * 1e6)) for n, result, speed in rates))


def steady(candidate, expected, runs=1):
    clock = iter(range(1000))
    return jobs.measure(candidate, expected, runs=2, clock=lambda: float(next(clock)))


def test_a_candidate_that_differs_or_fails_is_never_chosen():
    def boom() -> bytes:
        raise OSError("no such instruction")

    mixed = jobs.Job("j", "J", (jobs.Candidate("a", lambda: b"x", 100_000_000), jobs.Candidate("wrong", lambda: b"y", 900_000_000),
                                jobs.Candidate("broken", boom, 900_000_000), jobs.Candidate("absent", boom, 1, usable=False),
                                jobs.Candidate("better", lambda: b"x", 200_000_000)))
    out = select.run([mixed], {"cpu": "c"}, measure=steady)
    assert out["choices"]["j"]["choice"] == "better" and out["complete"]
    assert [c["passed"] for c in out["choices"]["j"]["candidates"]] == [True, False, False, False, True]
    assert "against" in out["choices"]["j"]["reason"]
    same = select.run([job("k", [("a", b"x", 100), ("b", b"x", 101)])], {}, measure=steady)
    assert "nothing was at least" in same["choices"]["k"]["reason"]
    none = select.run([jobs.Job("n", "N", (jobs.Candidate("x", boom, 1, usable=False),))], {}, measure=steady)
    assert none["choices"]["n"]["choice"] is None and "default" in none["choices"]["n"]["reason"]
    assert select.run([mixed], {}, measure=steady, cancelled=lambda: True)["complete"] is False


def test_the_real_jobs_agree_with_themselves(tmp_path):
    for each in (jobs.hashing(1 << 16, 4, cpus=4), jobs.ungrouping(4096), jobs.reading(tmp_path, 1 << 16)):
        expected = each.candidates[0].run()
        assert all(candidate.run() == expected for candidate in each.candidates), each.name


def test_the_result_belongs_to_one_machine(monkeypatch):
    facts = {"cpu": {"name": "a"}, "gpu": {"name": "g", "driver": "1"}}
    monkeypatch.setattr(select.jobs_mod, "hashing", lambda: job("hash_workers", [("3", b"x", 1)]))
    monkeypatch.setattr(select.jobs_mod, "ungrouping", lambda: job("ungroup", [("scalar", b"x", 1)]))
    monkeypatch.setattr(select.jobs_mod, "reading", lambda folder: job("read_block", [("65536", b"x", 1)]))
    select.tune_machine(facts)
    assert select.load(facts)["choices"] and select.load({**facts, "cpu": {"name": "b"}})["choices"] == {}
    assert select.choice("hash_workers", "1") == "3" and select.choice("nothing", "7") == "7"
    cache = api.open_cache()
    assert cache.hash_workers == 3 and cache.read_block == 65536
    cache.close()
    select.path().write_text(json.dumps({"version": 99}))
    with pytest.raises(DriverError):
        select.load()


def test_parallel_verification_finds_damage(tmp_path):
    cache = Cache(tmp_path / "c", budget_bytes=1 << 30, hash_workers=4, read_block=4096)
    digests = []
    for i in range(10):
        data = bytes([i]) * 9000
        source = tmp_path / f"s{i}"
        source.write_bytes(data)
        digests.append(hashlib.sha256(data).hexdigest())
        cache.adopt(source, digests[-1], "me")
    cache.path_of(digests[3]).write_bytes(b"damaged")
    cache.path_of(digests[7]).unlink()
    report = cache.verify_all()
    assert report == {"checked": 9, "damaged": [digests[3]], "missing": [digests[7]]}
    assert cache.verify_all(cancelled=lambda: True)["checked"] == 0
    cache.close()


def test_hardware_report_and_the_command(monkeypatch):
    monkeypatch.setattr(storage, "hardware_facts", lambda: {"cpu": {"name": "Test", "physical": 4, "logical": 8}, "ram_gb": 16,
                                                            "gpu": {"name": "G", "vram_gb": 8, "driver": "1"}, "sha": {}})
    monkeypatch.setattr(select.jobs_mod, "hashing", lambda: job("hash_workers", [("2", b"x", 1)]))
    monkeypatch.setattr(select.jobs_mod, "ungrouping", lambda: job("ungroup", [("scalar", b"x", 1)]))
    monkeypatch.setattr(select.jobs_mod, "reading", lambda folder: job("read_block", [("65536", b"x", 1)]))
    runner = CliRunner()
    before = runner.invoke(main.cli, ["driver", "hardware"])
    assert before.exit_code == 0 and "Not tuned yet" in before.output and "Test" in before.output
    after = runner.invoke(main.cli, ["driver", "hardware", "--tune"])
    assert after.exit_code == 0 and "hash_workers" in after.output
    out = json.loads(runner.invoke(main.cli, ["--output", "json", "driver", "hardware", "--show-choices"]).output)
    assert out["data"]["tuned"] and out["data"]["choices"]["hash_workers"]["choice"] == "2"


def test_the_preferred_kernel_is_only_a_known_one():
    from av_server import objcodec

    try:
        storage.prefer_ungroup("scalar")
        assert objcodec.PREFERRED_UNGROUP == "scalar" and objcodec.ungroup(objcodec.group(b"abcdefgh", 2), 2) == b"abcdefgh"
        storage.prefer_ungroup("quantum")
        assert objcodec.PREFERRED_UNGROUP == "auto"
        assert storage.ungroup(objcodec.group(b"abcde", 4), 4, "python") == b"abcde"
        assert storage.available_memory_mb() is None or storage.available_memory_mb() > 0
    finally:
        objcodec.PREFERRED_UNGROUP = "auto"


def test_a_processor_layout_that_cannot_be_read_is_left_unknown(tmp_path, monkeypatch):
    node = tmp_path / "node" / "node0" / "cpulist"
    node.mkdir(parents=True)  # a folder: reading it fails
    assert topo._linux_nodes(tmp_path) == ()

    def broken(*args):
        raise OSError("no such call")

    monkeypatch.setattr(topo, "_linux_caches", broken)
    monkeypatch.setattr(topo, "_windows_caches", broken)
    monkeypatch.delattr(topo.os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(topo.sys, "platform", "linux")
    found = topo.detect(tmp_path, tmp_path / "missing")
    assert found.allowed == tuple(range(os.cpu_count() or 1)) and found.groups == ()

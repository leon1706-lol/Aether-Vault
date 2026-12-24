"""Named workloads, their limits, and what a mount takes from them."""
from __future__ import annotations

import hashlib
import json

import pytest
from click.testing import CliRunner

from av_cli import main
from av_driver.cache.store import Cache
from av_driver.core import workloads
from av_driver.errors import DriverError


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))


def av(*args, code=0):
    result = CliRunner().invoke(main.cli, ["--output", "json", "driver", "workload", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output)


def test_register_list_change_remove():
    assert av("list")["data"]["workloads"] == []
    assert av("register", "train", "--bandwidth-mbps", "500", "--pattern", "shard")["data"]["bandwidth_mbps"] == 500
    assert av("limits", "train", "--cache-gb", "2", "--bandwidth-mbps", "0")["data"] == {"name": "train", "pattern": "shard", "cache_gb": 2.0}
    assert av("limits", "train")["data"]["cache_gb"] == 2.0
    text = CliRunner().invoke(main.cli, ["driver", "workload", "list"]).output
    assert "cache 2.0 GiB, shard" in text
    av("register", "bare")
    assert "no limits" in CliRunner().invoke(main.cli, ["driver", "workload", "list"]).output
    av("remove", "train")
    for args in (("limits", "train"), ("remove", "train")):
        assert av(*args, code=15)["ok"] is False


@pytest.mark.parametrize("name,limits", [("../x", {}), ("a", {"speed": 1}), ("a", {"cache_gb": -1}), ("a", {"cache_gb": True}),
                                         ("a", {"pattern": "zigzag"})])
def test_what_is_refused(name, limits):
    with pytest.raises(DriverError):
        workloads.register(name, **limits)


def test_a_broken_or_newer_file_is_reported():
    workloads.register("a")
    workloads.path().write_text("{", encoding="utf-8")
    with pytest.raises(DriverError, match="cannot be read"):
        workloads.listing()
    workloads.path().write_text('{"version": 2}', encoding="utf-8")
    with pytest.raises(DriverError, match="newer"):
        workloads.listing()


@pytest.mark.parametrize("text,value", [("500", 500), ("2K", 2000), ("1.5M", 1_500_000), ("1GiB", 1 << 30), ("50MB/s", 50_000_000),
                                        (7, 7)])
def test_amounts(text, value):
    assert workloads.amount(text, "x") == value


@pytest.mark.parametrize("bad", ["", "M", "-1", "0", 0, True, 1.5, "5X", None])
def test_bad_amounts(bad):
    with pytest.raises(DriverError, match="needs a size"):
        workloads.amount(bad, "x")


def test_a_mount_takes_the_lowest_limit():
    workloads.register("train", bandwidth_mbps=8, cache_gb=1)
    assert workloads.mount_limits(None) == (None, None)
    assert workloads.mount_limits("unknown", global_mbps=8) == (None, 1_000_000)
    assert workloads.mount_limits("train", "500M", "50MB/s", global_mbps=16) == (500_000_000, 1_000_000)
    assert workloads.mount_limits("train", "5G", "10KB/s") == (1 << 30, 10_000)


def test_a_capped_reader_drops_its_own_oldest_entries_first(tmp_path):
    cache = Cache(tmp_path / "cache", budget_bytes=10_000)
    files = {}
    for letter in "abcd":
        data = letter.encode() * 100
        files[letter] = (hashlib.sha256(data).hexdigest(), tmp_path / letter)
        files[letter][1].write_bytes(data)
    cache.set_quota("r#limit:job", 200)
    cache.adopt(files["a"][1], files["a"][0], "r#limit:job")
    cache.adopt(files["b"][1], files["b"][0], "r#limit:job")
    cache.grant("other", files["a"][0])
    cache.adopt(files["c"][1], files["c"][0], "r#limit:job")  # `a` goes for this reader; the other one still has it
    assert not cache.may_read("r#limit:job", files["a"][0]) and cache.may_read("other", files["a"][0]) and cache.path_of(files["a"][0]).is_file()
    cache.adopt(files["d"][1], files["d"][0], "r#limit:job")  # `b` had no other reader: it is gone
    assert not cache.path_of(files["b"][0]).is_file() and cache.usage("r#limit:job") == 200
    cache.pin("keep", files["c"][0])
    cache.pin("keep", files["d"][0])
    with pytest.raises(DriverError, match="more than its limit"):
        cache.adopt(files["a"][1], files["a"][0], "r#limit:job")
    cache.close()


def test_a_mount_with_caps_reads_everything_within_them(tmp_path, monkeypatch):
    from av_driver.fs import manager as manager_mod
    from tests.driver.filesystem.test_manager import FakeAdapter

    monkeypatch.setenv("AV_NO_DAEMON", "1")
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    contents = {f"{letter}.ckpt": letter.encode() * 3000 for letter in "abc"}
    for name, data in contents.items():
        (root / name).write_bytes(data)
    for args in (["init", "--mode", "local", "--yes", "--no-repl"], ["add", "."], ["commit", "-m", "1", "--no-upload"]):
        assert CliRunner().invoke(main.cli, args).exit_code == 0, args
    adapter = FakeAdapter()
    mounts = manager_mod.MountManager(adapter, wait=5)
    workloads.register("small", cache_gb=1)
    for name, extra in (("capped", {"cache_limit": 7000, "bandwidth": "100MB/s"}), ("named", {"workload": "small"})):
        point = tmp_path / name
        point.mkdir()
        record = mounts.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "name": name, **extra})
        host = adapter.hosts[record["path"]]
        mounted = next(m for m in mounts._mounted.values() if m.record["id"] == record["id"])
        assert ("#limit:small" in mounted.limit_scope) == (name == "named")
        for file, data in contents.items():
            handle = host.open(host.lookup(1, file))
            assert host.read(handle, 0, 10_000) == data
            host.release(handle)
        scope, cache_dir = mounted.limit_scope, mounted.cache.root
        mounts.unmount(name)
        cache = Cache(cache_dir, budget_bytes=1 << 20)
        assert (cache.quota_of(scope) is None) == (name == "capped")
        cache.close()

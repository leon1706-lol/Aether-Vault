"""The object API over `av_driver.api`: what it forwards, what it cleans up, and its async face."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import av_driver
from av_driver import aio, api, public
from av_driver.errors import DriverError
from av_sdk import storage


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    seen: list[tuple] = []

    def mount(path, repo_root=None, **options):
        seen.append(("mount", path, repo_root, options))
        if options.get("ref") == "broken":
            raise DriverError("mount_failed", "no")
        return {"id": "1", "path": path, "commit": "c" * 64, "mode": options.get("mode", "read-only"), "layout": None}

    monkeypatch.setattr(api, "mount", mount)
    monkeypatch.setattr(api, "unmount", lambda target, discard=False: {"id": "1", "path": target, "extra_thing": 1})
    monkeypatch.setattr(api, "mounts", lambda: [{"id": "1", "path": "/m", "name": "n"}])
    for name in ("overlay_diff", "overlay_discard", "cache_clear", "cache_verify", "status", "capabilities", "start", "stop"):
        monkeypatch.setattr(api, name, lambda *a, _n=name: {"called": _n, "args": list(a)})
    monkeypatch.setattr(api, "overlay_commit", lambda *a, **named: {"commit": "x", "args": list(a), **named})
    monkeypatch.setattr(api, "doctor", lambda fix=False: {"fix": fix})
    monkeypatch.setattr(api, "configure", lambda profile=None, sets=None: {"profile": profile, "sets": sets})
    monkeypatch.setattr(api, "cache_stats", lambda: {"objects": 2, "bytes": 5, "budget_bytes": 9, "hot_bytes": 0})
    monkeypatch.setattr(api, "cache_pin", lambda *a: {"args": list(a)})
    monkeypatch.setattr(api, "cache_quota", lambda *a: {"args": list(a)})
    return seen


def test_the_names_are_loaded_from_the_package():
    assert av_driver.Driver is public.Driver and av_driver.Mount is public.Mount and av_driver.DriverError is DriverError
    with pytest.raises(AttributeError):
        av_driver.nothing  # noqa: B018


def test_mounts_without_a_path_get_a_folder_that_closing_removes(calls, tmp_path):
    with av_driver.Driver.open() as driver:
        path = driver.fs.mount(av_driver.Mount(repo=str(tmp_path), ref="main", name="n", labels=("a=1",), cache_limit="1G"))
        assert Path(path).is_dir() and Path(path).parent.name == "mnt"
        _, _, local, options = calls[0]
        assert local == str(tmp_path) and options == {"repo": str(tmp_path), "repo_spec": None, "ref": "main", "name": "n",
                                                      "mode": "read-only", "cache_limit": "1G", "labels": ["a=1"]}
        own = tmp_path / "own"
        own.mkdir()
        driver.fs.mount(av_driver.Overlay(repo=str(tmp_path), path=str(own)))
        assert calls[1][3]["mode"] == "overlay"
        with pytest.raises(DriverError):
            driver.fs.mount(av_driver.Mount(ref="broken"))
        assert len(list((tmp_path / "driver" / "mnt").iterdir())) == 1
    assert not Path(path).exists() and own.is_dir()


def test_closing_accepts_a_mount_someone_else_took_down(calls, monkeypatch, tmp_path):
    driver = av_driver.Driver()
    path = driver.fs.mount(av_driver.Mount(repo=str(tmp_path)))

    def gone(target, discard=False):
        raise DriverError("not_found", "nothing is mounted")

    monkeypatch.setattr(api, "unmount", gone)
    driver.close()
    assert not Path(path).exists()
    path = driver.fs.mount(av_driver.Mount(repo=str(tmp_path)))
    Path(path, "left").write_text("x", encoding="utf-8")

    def busy(target, discard=False):
        raise DriverError("validation", "files are open")

    monkeypatch.setattr(api, "unmount", busy)
    with pytest.raises(DriverError, match="open"):
        driver.close()
    monkeypatch.setattr(api, "unmount", gone)
    driver.close()
    assert Path(path, "left").is_file()  # a folder that is not empty is left alone


def test_a_remote_address_is_resolved_through_the_contract(calls, monkeypatch):
    monkeypatch.setattr(storage, "remote_spec", lambda spec, root=None: {"kind": "remote", "url": "u", "project": spec, "token": None})
    av_driver.Driver().fs.mount(av_driver.Mount(repo="remote://p"))
    _, _, local, options = calls[0]
    assert local is None and options["repo_spec"]()["project"] == "remote://p"


def test_answers_and_limits(calls):
    driver = av_driver.Driver()
    assert [m.to_dict()["name"] for m in driver.fs.mounts()] == ["n"]
    assert driver.fs.unmount("/m").to_dict()["extra_thing"] == 1
    assert driver.fs.diff("/m")["called"] == "overlay_diff" and driver.fs.discard("/m")["called"] == "overlay_discard"
    assert driver.fs.commit("/m", "msg", "b", True)["args"] == ["/m", "msg", "b", True]
    assert driver.fs.commit("/m", "msg", into="/kept")["into"] == "/kept"
    stats = driver.cache.stats()
    assert stats.objects == 2 and stats.to_dict() == {"objects": 2, "bytes": 5, "budget_bytes": 9, "hot_bytes": 0}
    assert driver.cache.clear()["called"] == "cache_clear" and driver.cache.verify()["called"] == "cache_verify"
    assert driver.cache.pin("n", ["d"])["args"] == ["n", ["d"], False] and driver.cache.quota("s", 5)["args"] == ["s", 5, False]
    assert driver.status()["called"] == "status" and driver.capabilities()["called"] == "capabilities"
    assert driver.start()["called"] == "start" and driver.stop()["called"] == "stop" and driver.doctor(True) == {"fix": True}
    assert driver.configure(av_driver.Limits(workers=4), "minimal") == {"profile": "minimal", "sets": {"workers": "4"}}
    assert driver.configure(profile="balanced") == {"profile": "balanced", "sets": None}


def test_workloads_through_the_object(calls):
    workloads = av_driver.Driver().workloads
    assert workloads.register("train", bandwidth_mbps=500) == av_driver.Workload("train", 500)
    assert workloads.limits("train", cache_gb=2.0).cache_gb == 2.0 and workloads.limits("train").bandwidth_mbps == 500
    assert [w.name for w in workloads.list()] == ["train"]
    workloads.remove("train")
    assert workloads.list() == []


def test_warming_reads_a_local_repository(calls, monkeypatch, tmp_path):
    class Repository:
        root = tmp_path

    monkeypatch.setattr(storage, "open_repository", lambda path: Repository())
    monkeypatch.setattr(api, "cache_warm", lambda *a: {"args": a})
    assert av_driver.Driver().cache.warm(str(tmp_path), "main", ["a"])["args"][1:] == (f"local:{tmp_path}", "main", ["a"], None, False)


def test_the_async_face_runs_the_same_calls(calls, tmp_path):
    async def go():
        async with aio.Driver.open() as driver:
            path = await driver.fs.mount(av_driver.Mount(repo=str(tmp_path)))
            assert (await driver.cache.stats()).objects == 2 and (await driver.status())["called"] == "status"
            for name in ("_close", "nothing"):
                with pytest.raises(AttributeError):
                    getattr(driver.fs, name)
            return path

    path = asyncio.run(go())
    assert not Path(path).exists()

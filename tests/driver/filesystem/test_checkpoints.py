"""The checkpoint folder: finished files are committed by themselves, unfinished ones wait, failures lose nothing."""
from __future__ import annotations

import json
import os
import sys
import struct
import time
from pathlib import Path

import pytest

from av_driver.cache.memory import MemoryCache
from tests.driver.listing import listdir
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs import checkpoints, writeback
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager
from av_driver.fs.overlay import Overlay
from av_driver.io.engine import Engine
from av_sdk import storage

from .test_history import repository  # noqa: F401


def model(text: bytes) -> bytes:
    header = json.dumps({"w": {"dtype": "U8", "shape": [len(text)], "data_offsets": [0, len(text)]}}).encode()
    return struct.pack("<Q", len(header)) + header + text


@pytest.fixture
def folder(repository, tmp_path):  # noqa: F811
    root, _ = repository
    opened = storage.open_repository(root)
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    engine = Engine(opened.objects, cache.partial_dir(), workers=2, inflight_bytes=1 << 26)
    service = ObjectService(cache, engine, "test", MemoryCache(1 << 20))
    overlay = Overlay(opened.resolve("HEAD"), service, tmp_path / "up", adopt=True)
    yield root, overlay, checkpoints.Committer(overlay, str(root), "training-run-1", settle=0.0), service
    engine.close()
    cache.close()


def put(overlay, name: str, data: bytes, keep_open: bool = False) -> int:
    handle = overlay.create(1, name)
    overlay.write(handle, 0, data)
    if not keep_open:
        overlay.release(handle)
    return handle


def committed_files(root, commit) -> dict[str, int]:
    return {p: e.size for p, e in storage.open_repository(root).resolve(commit).files.items()}


def test_finished_files_are_committed_and_unfinished_ones_wait(folder):
    root, overlay, committer, _ = folder
    assert committer.run_once() is None
    open_handle = put(overlay, "step-1.bin", b"still writing", keep_open=True)
    put(overlay, "step-0.bin", b"done")
    put(overlay, "model.safetensors", model(b"abc")[:-1])  # cut short
    put(overlay, "scratch.tmp", b"x")
    first = committer.run_once()
    assert first and "step-0.bin" in committed_files(root, first)
    assert not {"step-1.bin", "model.safetensors", "scratch.tmp"} & set(committed_files(root, first))
    assert committer.status()["waiting"] == ["model.safetensors", "scratch.tmp", "step-1.bin"]
    assert committer.run_once() is None  # nothing is committed twice
    overlay.release(open_handle)
    handle = overlay.open(overlay.lookup(1, "model.safetensors"), 0o2 | 0o1000)
    overlay.write(handle, 0, model(b"abc"))
    overlay.release(handle)
    second = committer.run_once()
    files = committed_files(root, second)
    assert {"step-0.bin", "step-1.bin", "model.safetensors"} <= set(files) and "scratch.tmp" not in files
    assert overlay.diff()["added"] == ["scratch.tmp"] and storage.open_repository(root).branches()["training-run-1"] == second
    assert storage.open_repository(root).branches()["main"] != second  # the checked-out branch never moves


def test_shards_of_one_model_go_together(folder):
    root, overlay, committer, _ = folder
    index = json.dumps({"weight_map": {"a": "m-1.safetensors", "b": "m-2.safetensors"}}).encode()
    put(overlay, "m.safetensors.index.json", index)
    put(overlay, "m-1.safetensors", model(b"one"))
    assert committer.run_once() is None
    put(overlay, "m-2.safetensors", model(b"two"))
    commit = committer.run_once()
    assert {"m.safetensors.index.json", "m-1.safetensors", "m-2.safetensors"} <= set(committed_files(root, commit))
    handle = overlay.open(overlay.lookup(1, "m-1.safetensors"), 0o2 | 0o1000)  # one shard is written again
    overlay.write(handle, 0, model(b"new"))
    overlay.release(handle)
    assert committer.run_once() != commit
    assert checkpoints.shard_groups({"d/x.safetensors.index.json": Path("nope")}) == [["d/x.safetensors.index.json",
                                                                                     "d/x.safetensors.index.json (unreadable)"]]


def test_a_failed_commit_keeps_the_file_and_says_why(folder, monkeypatch):
    root, overlay, committer, _ = folder
    put(overlay, "w.bin", b"weights")
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (True, "review"))
    assert committer.run_once() is None and "frozen (review)" in committer.status()["last_error"]
    monkeypatch.setattr(storage.Repository, "frozen", lambda self: (False, ""))

    def full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(storage, "commit_changes", full)
        assert committer.run_once() is None and committer.status()["last_error"] == "disk full"
    assert overlay.diff()["added"] == ["w.bin"]
    commit = committer.run_once()
    assert commit and committer.status()["last_error"] is None and "w.bin" in committed_files(root, commit)


def test_writing_while_a_commit_runs_goes_to_a_copy(folder, monkeypatch):
    root, overlay, committer, _ = folder
    put(overlay, "w.bin", b"version one")
    real = storage.commit_changes

    def slow(*args, **kwargs):
        handle = overlay.open(overlay.lookup(1, "w.bin"), 0o2)  # the program writes again mid-commit
        overlay.write(handle, 0, b"VERSION TWO")
        overlay.release(handle)
        return real(*args, **kwargs)

    monkeypatch.setattr(storage, "commit_changes", slow)
    first = committer.run_once()
    monkeypatch.setattr(storage, "commit_changes", real)
    assert committed_files(root, first)["w.bin"] == len(b"version one")
    second = committer.run_once()
    assert second != first and overlay.diff() == {"added": [], "modified": [], "removed": []}


def test_the_thread_commits_and_the_branch_must_be_its_own(folder):
    root, overlay, committer, _ = folder
    for branch, word in (("main", "never committed"), ("master", "never committed")):
        assert word in checkpoints.refusal(storage.open_repository(root), branch)
    put(overlay, "a.bin", b"a")
    committer.start(every=0.05)
    end = time.time() + 30
    while not committer.commits and time.time() < end:
        time.sleep(0.05)
    put(overlay, "b.bin", b"b")
    committer.stop()
    assert len(committer.commits) >= 1 and overlay.diff()["added"] == []


@pytest.mark.skipif(default_adapter(None) is None or not getattr(default_adapter(None), "writable", True),
                    reason="needs a writable filesystem driver")
def test_a_real_checkpoint_folder(repository, tmp_path):  # noqa: F811
    root, _ = repository
    point = tmp_path / "ckpt"
    point.mkdir()
    manager = MountManager(wait=30)
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(root)}, "checkpoints": "training-run-7", "name": "k",
            "settle": 0.2}
    with pytest.raises(DriverError):
        manager.mount({**spec, "checkpoints": "main"})
    manager.mount(spec)
    try:
        (point / "step.bin").write_bytes(os.urandom(100_000))
        end = time.time() + 40
        while not manager.listing()[0]["checkpoint_status"]["commits"] and time.time() < end:
            time.sleep(0.1)
        status = manager.listing()[0]["checkpoint_status"]
        assert status["commits"] and status["last_error"] is None, status
        (point / "half.tmp").write_bytes(b"x")  # still waiting: it survives the unmount
    finally:
        manager.unmount_all()
    assert "step.bin" in committed_files(root, storage.open_repository(root).branches()["training-run-7"])
    manager.mount(spec)
    try:
        assert listdir(point) == ["half.tmp", "step.bin", "sub"]
    finally:
        manager.unmount_all()


@pytest.mark.skipif(default_adapter(None) is None or not getattr(default_adapter(None), "writable", True),
                    reason="needs a writable filesystem driver")
def test_the_runtime_ending_never_discards_overlay_changes(repository, tmp_path):  # noqa: F811
    root, _ = repository
    point = tmp_path / "work"
    point.mkdir()
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(root)}, "mode": "overlay", "name": "keep"}
    manager = MountManager(wait=30)
    manager.mount(spec)
    (point / "unsaved.txt").write_bytes(b"precious")
    manager.unmount_all()  # what a runtime does when it stops
    assert manager.count() == 0
    manager.mount(spec)
    try:
        assert (point / "unsaved.txt").read_bytes() == b"precious"
    finally:
        manager.unmount("keep", discard=True)


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
@pytest.mark.skipif(sys.platform == "darwin", reason="FUSE-T keeps the folder after a kill: a named limit of the macOS preview")
def test_a_killed_runtime_leaves_no_dead_folder(repository, tmp_path):  # noqa: F811
    """The real thing: a runtime process with a mount is ended without warning, the watchdog releases the mount."""
    from av_driver import api
    from av_driver.core import runtime, safemode, state

    root, _ = repository
    state.enable(["fs"])
    point = tmp_path / "dead"
    point.mkdir()
    api.mount(str(point), repo=str(root))
    try:
        assert (point / "sub" / "note.txt").exists()
        endpoint = runtime.running()
        deadline = time.time() + 30
        while not runtime.beat_path().exists() and time.time() < deadline:
            time.sleep(0.2)
        time.sleep(2.5)  # the watchdog has started and read a beat
        os.kill(int(endpoint["pid"]), 9 if os.name != "nt" else 15)
        deadline = time.time() + 30
        while safemode.status()["crashes"] == 0 and time.time() < deadline:
            time.sleep(0.2)
        assert safemode.status()["crashes"] == 1

        def there() -> bool:
            try:
                return (point / "sub").exists()
            except OSError:  # counted as a crash, not yet released: the dead mount answers "not connected"
                return True

        end = time.time() + 15
        while there() and time.time() < end:
            time.sleep(0.2)
        assert not there() and runtime.running() is None
    finally:
        runtime.stop_runtime()


def test_a_fault_nobody_foresaw_is_reported_and_the_commits_go_on(folder, monkeypatch):
    root, overlay, committer, _ = folder
    real, calls = committer.run_once, []

    def faulty(final: bool = False):
        calls.append(final)
        if len(calls) == 1:
            raise RuntimeError("something odd")
        return real(final)

    monkeypatch.setattr(committer, "run_once", faulty)
    put(overlay, "a.bin", b"a")
    committer.start(every=0.05)
    end = time.time() + 30
    while not committer.commits and time.time() < end:
        time.sleep(0.05)
    committer.stop()
    assert committer.commits and len(calls) > 1

    writer = writeback.Writer(overlay, str(root), "written-back", name="m")
    monkeypatch.setattr(writer, "run_once", lambda: (_ for _ in ()).throw(RuntimeError("something odd")))
    writer._guarded()  # the loop's one round: it must come back
    assert writer.status()["last_error"] == "RuntimeError: something odd"

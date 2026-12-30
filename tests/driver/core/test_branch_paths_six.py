"""The rarer sides of the overlay, write-back, checkpoints, addresses and shared GPU memory."""
# ruff: noqa: F811 -- the fixture is imported from another test module
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from av_driver import addresses
from av_driver.accel import sharing
from av_driver.errors import DriverError
from av_driver.fs import checkpoints, writeback
from av_driver.fs.tree import ROOT
from tests.driver.accel.test_pipeline import model_file
from tests.driver.accel.test_sharing import TENSORS, card, run_owner, wait_for  # noqa: F401
from tests.driver.filesystem.test_overlay import env  # noqa: F401


class Lock:
    def __init__(self, on_enter=lambda: None):
        self.on_enter = on_enter

    def __enter__(self):
        self.on_enter()

    def __exit__(self, *exc):
        return None


def test_replaying_an_unknown_step_and_a_taken_inode_number(env):
    make, _, _ = env
    host = make()
    before = dict(host.view)
    host._apply({"t": "something newer"})
    assert host.view == before
    host._path[len(host._path) + 1] = "taken"
    assert host._ino_for("fresh.txt") == len(host._path)


def test_partly_copied_files(env):
    make, snap, _ = env
    host = make()
    with pytest.raises(DriverError, match="is not mounted"):
        host._base_of(SimpleNamespace(path="gone", digest="x"))
    host._lazy[50] = SimpleNamespace(lock=Lock(lambda: host._lazy.pop(50)))  # finished while we waited for its lock
    assert host._on_lazy(50, lambda found: "never") == (False, None)
    seen = []
    host._lazy[51] = SimpleNamespace(lock=Lock(), sync=lambda fd: seen.append(("sync", fd)),
                                     truncate=lambda fd, size: seen.append(("cut", fd, size)))
    host._sync(51, 7)
    host._cut(51, 7, 3)
    assert seen == [("sync", 7), ("cut", 7, 3)]
    entry = snap.files["README.md"]
    host._lazy = {52: SimpleNamespace(path="README.md", digest=entry.hash, lock=Lock())}
    host._keep_base(snap)  # the new version holds the same bytes: nothing has to be copied
    assert 52 in host._lazy
    host._lazy = {}


def test_upper_files_that_cannot_be_removed_and_strays_at_discard(env, monkeypatch):
    make, _, _ = env
    host = make()
    stray = host.files_dir / "999"
    stray.write_bytes(b"left over")
    real = Path.unlink

    def held(path, *args, **kwargs):
        if path.name == "999":
            raise OSError("in use")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", held)
    host._drop_orphans()
    assert stray.exists()
    monkeypatch.setattr(Path, "unlink", real)
    host.discard()
    assert not stray.exists()


def test_a_handle_closed_quietly_is_released_before_going_back(env):
    make, snap, _ = env
    host = make()
    host.write(host.create(ROOT, "new.txt"), 0, b"one")
    for handle in list(host._handles):
        host.release(handle)
    host.save_point("manual")
    number = int(host.points()[0]["id"])
    host._quiet.add(12345)
    released = []
    real = host.release

    def release(handle):
        released.append(handle)
        host._quiet.discard(handle)
        if handle != 12345:
            real(handle)

    host.release = release
    host.restore_point(number, snap)
    assert released == [12345]


def writer(tmp_path, states, view, changes=(), base=()):
    files = tmp_path / "files"
    files.mkdir(exist_ok=True)
    for number, content in view.values():
        (files / str(number)).write_bytes(content)
    overlay = SimpleNamespace(files_dir=files, view={p: ("u", n) for p, (n, _c) in view.items()},
                              upper_states=lambda: states, changes=lambda: set(changes), upper=lambda fid: None,
                              snapshot=SimpleNamespace(files=set(base), commit="c"), last_change=0.0)
    return writeback.Writer(overlay, str(tmp_path), "work", name="w", settle=30, group=1 << 30)


def test_shards_that_are_already_committed_count_and_small_changes_wait(tmp_path):
    index = json.dumps({"weight_map": {"a": "one.safetensors", "b": "two.safetensors"}}).encode()
    name = "m.safetensors.index.json"
    found = writer(tmp_path, {name: (False, 1000.0, "v1")}, {name: (1, index)}, base=("one.safetensors", "two.safetensors"))
    chosen, _size = found._finished(True, None)
    assert chosen == {name: "v1"}
    waiting = writer(tmp_path, {"a.txt": (False, 2.0, "v1")}, {"a.txt": (2, b"x")})
    assert waiting._finished(False, None)[0] == {}  # quiet for a moment, but the group is not due yet


def test_a_commit_that_fails_for_another_reason_is_kept_for_the_next_round(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise writeback.storage.StorageError("disk_full", "no room")

    repository = SimpleNamespace(frozen=lambda: (False, ""), branches=lambda: {}, queued=lambda: [],
                                 follow=lambda branch: SimpleNamespace(online=False, remote=""))
    monkeypatch.setattr(writeback.storage, "open_repository", lambda root: repository)
    monkeypatch.setattr(writeback.storage, "commit_changes", fail)
    found = writer(tmp_path, {"a.txt": (False, 100.0, "v1")}, {"a.txt": (3, b"x")})
    found.overlay.save_point = lambda reason: None
    found.overlay.commit_sources = lambda: {"a.txt": tmp_path / "files" / "3"}
    found.overlay.freeze = lambda paths: None
    found.overlay.thaw = lambda: None
    assert found.run_once(final=True) is None and "no room" in found.last_error  # waits for the next round


def test_a_paused_writer_uploads_only_when_half_the_room_is_used(tmp_path):
    found = writer(tmp_path, {}, {})
    ran = []

    def run_once(final=False, wanted=None):
        ran.append(len(ran))
        found._stop.set()

    found.run_once = run_once
    found.paused, found.limit, found._unsent = True, 100, 60
    found.start(0.01)
    found._thread.join(5)
    assert ran == [0]
    quiet = writer(tmp_path, {}, {})
    quiet.paused = True
    quiet.run_once = lambda final=False, wanted=None: ran.append("never")
    quiet.start(0.01)
    threading.Event().wait(0.1)
    quiet._stop.set()
    quiet._thread.join(5)
    assert ran == [0]


def test_checkpoints_stop_without_ever_having_started(tmp_path):
    committer = checkpoints.Committer(SimpleNamespace(), str(tmp_path), "runs-a")
    committer.stop(final=False)
    assert committer._thread is None


def test_a_digest_that_only_a_missing_or_other_file_holds(monkeypatch):
    other = SimpleNamespace(pieces=(SimpleNamespace(digest="elsewhere", size=1),), hash="other", path="kept")
    repository = SimpleNamespace(object_users=lambda digests: {digests[0]: [{"path": "gone", "commit": "c"},
                                                                          {"path": "kept", "commit": "c"}]},
                                 resolve=lambda commit: SimpleNamespace(files={"kept": other}))
    monkeypatch.setattr(addresses, "_open", lambda spec: (repository, "scope"))
    with pytest.raises(DriverError, match="you may read"):
        addresses._open_digest(SimpleNamespace(digest="d" * 64), None, None)


def test_tensors_of_a_gguf_file_are_read_by_the_gguf_reader(monkeypatch):
    monkeypatch.setattr(addresses, "open_gguf", lambda snapshot, path, read, stored: SimpleNamespace(of=("gguf", path)))
    version = SimpleNamespace(snapshot=object(), service=None)
    assert addresses.Version.tensors(version, "m.GGUF").of == ("gguf", "m.GGUF")


def test_an_owner_that_is_already_done_accepts_nobody(tmp_path, card):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    owner = sharing.Owner(spec, card)
    owner.ended.set()
    owner.serve(sharing.address_of(spec), sharing.secret())


def test_the_wait_for_the_first_program_changes_nothing_once_one_came(tmp_path, card):
    model_file(tmp_path / "m.safetensors", TENSORS)
    spec = sharing.spec_of(tmp_path / "m.safetensors", None, None, "standin")
    owner, thread = run_owner(spec, card, first_user=1.0)
    attached = sharing.attach(sharing.address_of(spec), sharing.secret(), card)
    wait_for(lambda: owner.state[0])
    time.sleep(1.3)
    assert not owner.ended.is_set()
    attached.close()
    thread.join(20)
    assert owner.ended.is_set()


def test_the_log_is_cut_into_five_files(monkeypatch):
    from av_driver.core import runtime

    runtime.rotate_log()  # no log yet
    path = runtime.log_path()
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(runtime, "LOG_BYTES", 4)
    path.write_bytes(b"four")
    runtime.rotate_log()
    assert path.read_bytes() == b"four"
    with open(path, "ab") as held:  # as the running Driver holds it
        for number in range(7):
            path.write_bytes(f"round {number}".encode())
            runtime.rotate_log()
        held.write(b"after")
    assert path.read_bytes() == b"after"
    kept = sorted(p.name for p in path.parent.glob("driver.log*"))
    assert kept == ["driver.log", "driver.log.1", "driver.log.2", "driver.log.3", "driver.log.4"]
    assert path.with_name("driver.log.1").read_bytes() == b"round 6"
    assert path.with_name("driver.log.4").read_bytes() == b"round 3"


def test_the_doctor_names_what_failed_its_self_test():
    from av_driver import api
    from av_driver.tune import select

    def found():
        return next(c for c in api.doctor()["checks"] if c["name"] == "tuning self-test")

    assert found()["ok"]
    path = select.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": select.VERSION, "choices": {"ungroup": {"candidates": [
        {"name": "scalar", "usable": True, "passed": True}, {"name": "avx2", "usable": True, "passed": False},
        {"name": "neon", "usable": False, "passed": False}]}}}), encoding="utf-8")
    failed = found()
    assert not failed["ok"] and "ungroup: avx2" in failed["detail"] and "neon" not in failed["detail"]
    path.write_text('{"version": 99}', encoding="utf-8")
    assert not found()["ok"]


def test_numa_nodes_of_a_windows_answer():
    import struct

    from av_driver.compute import topology

    def record(relation: int, node: int, mask: int, group: int = 0) -> bytes:
        return struct.pack("<III18xHQH6x", relation, 48, node, 1, mask, group)

    data = record(topology.RELATION_NUMA, 1, 0b1100) + record(topology.RELATION_CACHE, 0, 1) + record(topology.RELATION_NUMA, 0, 0b0011)
    assert topology.parse_windows_nodes(data) == ((0, 1), (2, 3))
    assert topology.parse_windows_nodes(record(topology.RELATION_NUMA, 0, 1, group=1)) == ((64,),)
    assert topology.parse_windows_nodes(struct.pack("<II40x", 1, 0)) == ()
    assert topology.detect().allowed


def test_the_kind_of_disk_is_read_where_the_system_says(tmp_path, monkeypatch):
    import os

    from av_driver.compute import disk

    assert disk.kind(tmp_path / "not" / "yet" / "there") in ("ssd", "hdd", "unknown")
    monkeypatch.setattr(disk.sys, "platform", "win32")
    for answer, kind in ((False, "ssd"), (True, "hdd"), (None, "unknown")):
        monkeypatch.setattr(disk, "_windows_seek_penalty", lambda drive, a=answer: a)
        assert disk.kind(tmp_path) == kind
    monkeypatch.setattr(disk.sys, "platform", "linux")
    monkeypatch.setattr(disk.os, "major", lambda device: 8, raising=False)
    monkeypatch.setattr(disk.os, "minor", lambda device: 1, raising=False)

    class Root:  # Linux names a device "8:1", which Windows does not allow as a file name
        def __truediv__(self, name: str):
            return tmp_path / "sys" / name.replace(":", "-")

    assert disk.kind(tmp_path, Root()) == "unknown"
    partition = tmp_path / "sys" / "8-1"
    partition.mkdir(parents=True)
    (tmp_path / "sys" / "queue").mkdir()
    (tmp_path / "sys" / "queue" / "rotational").write_text("1\n")
    assert disk.kind(tmp_path, Root()) == "hdd"  # the disk above the partition
    (partition / "queue").mkdir()
    (partition / "queue" / "rotational").write_text("0\n")
    assert disk.kind(tmp_path, Root()) == "ssd"
    assert os.path.isdir(partition)


def test_the_card_connection_comes_from_the_vendors_tool():
    import subprocess
    from types import SimpleNamespace

    from av_driver.compute import disk

    def answers(code, text):
        return lambda *a, **k: SimpleNamespace(returncode=code, stdout=text)

    assert disk.pcie_links(answers(0, "4, 16\n[N/A], [N/A]\n")) == ["PCIe 4.0 x16"]
    assert disk.pcie_links(answers(9, "4, 16\n")) == []

    def missing(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    assert disk.pcie_links(missing) == [] and isinstance(disk.pcie_links(), list)
    assert subprocess.run  # the real one is only called, never replaced


def test_inspect_counts_the_pieces_stored_compressed(tmp_path):
    from types import SimpleNamespace

    from av_driver import api

    entry = SimpleNamespace(kind="chunked", size=3, type="file", blocks=None,
                            pieces=[SimpleNamespace(digest=d, blocks=None) for d in ("packed", "plain", "gone")])
    snapshot = SimpleNamespace(files={"f": entry}, commit="c" * 64)
    local = SimpleNamespace(has=lambda d: d != "gone", raw_path_or_none=lambda d: None if d != "plain" else tmp_path)
    assert api.inspect_file(SimpleNamespace(resolve=lambda ref: snapshot, objects=local), "f")["compressed_pieces"] == 1
    registry = SimpleNamespace(resolve=lambda ref: snapshot, objects=SimpleNamespace())
    assert api.inspect_file(registry, "f")["compressed_pieces"] is None

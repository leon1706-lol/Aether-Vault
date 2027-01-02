"""Rare paths: each is a refusal or a fallback that must do what it says when it happens."""
from __future__ import annotations

import json
import socket
import threading
import types

import pytest
from click.testing import CliRunner

from av_engine import blocklist
from av_areas.evaluation.service import company as company_rules
from av_cli import main
from av_driver import addresses, api
from av_driver.accel import control
from av_driver.bench import workloads
from av_driver.cache.ranged import RangedReader
from av_driver.compute import topology
from av_driver.core import ipc
from av_driver.data.gguf import open_gguf
from av_driver.errors import DriverError
from av_driver.fabric import client as fabric
from av_driver.fabric import group
from av_driver.fs import archives, mountpoint
from av_driver.fs.adapters import kernel as kernel_adapter
from av_driver.fs.adapters import projfs
from av_driver.fs.manager import MountManager
from av_driver.lake import mounting
from av_driver.peer import client as peer_client
from av_driver.peer import server as peer_server
from av_sdk import storage
from av_sdk.storage import FileEntry, Piece, Snapshot

from ..filesystem.test_archives import entry_of, tarred
from ..filesystem.test_manager import FakeAdapter, home  # noqa: F401
from ..kernel.test_kernel_runtime import version  # noqa: F401
from ..filesystem.test_checkpoints import folder  # noqa: F401
from ..filesystem.test_history import repository  # noqa: F401
from av_areas.system.command.driver import group as driver_group


def test_closing_a_controller_twice_does_nothing_the_second_time():
    closed = threading.Event()
    closed.set()
    one = control.Controller.__new__(control.Controller)
    one.closed = closed
    one.close()


def test_an_address_grants_the_checksum_lists_it_needs(monkeypatch):
    known = []
    version_ = addresses.Version.__new__(addresses.Version)
    version_.service = types.SimpleNamespace(know=lambda digest: known.append(digest) or True)
    version_.ranged = types.SimpleNamespace(stored_index=lambda *a: "index", read=None)
    piece = Piece("p" * 64, 0, 4, "w", "l" * 64)
    entry = FileEntry("m.gguf", 4, "h" * 64, "data", "layered", (piece,), blocks="f" * 64)
    version_._known = {}
    monkeypatch.setattr(addresses, "read_entry", lambda *a: a[-1](0) or b"data")
    assert version_.read(entry) == b"data" and known == ["p" * 64, "l" * 64]
    version_.snapshot = Snapshot("c" * 64, "main", 0.0, {"m.gguf": entry})
    monkeypatch.setattr(addresses, "open_gguf", lambda snapshot, path, read, stored: types.SimpleNamespace(of=stored(entry)))
    assert version_.tensors("m.gguf").of == "index" and known[-1] == "f" * 64


def test_a_stored_index_of_another_object_is_not_used(tmp_path):
    held = tmp_path / "list"
    held.write_text(json.dumps({"av_blocks": 1, "object": "other", "size": 4, "gguf": []}))

    class Lease:
        path = held

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    reader = RangedReader.__new__(RangedReader)
    reader.service = types.SimpleNamespace(get=lambda *a: Lease())
    assert reader.stored_index("mine", 4, "l" * 64, "gguf") is None


def test_a_stored_tensor_index_saves_reading_the_header():
    entry = FileEntry("m.gguf", 64, "h" * 64, "data", "layered", (Piece("p" * 64, 0, 64, "all"),), blocks="f" * 64)
    opened = open_gguf(Snapshot("c" * 64, "main", 0.0, {"m.gguf": entry}), "m.gguf",
                       lambda *a: pytest.fail("the header was read"), lambda _e: [32, [["w", 0, [2], 0]]])
    assert opened.tensors["w"].size == 8


def test_memory_nodes_that_cannot_be_read_are_left_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(topology.sys, "platform", "linux")

    def broken(_root):
        raise OSError("gone")

    monkeypatch.setattr(topology, "_linux_nodes", broken)
    assert topology.detect(tmp_path, tmp_path / "cpu.max").nodes == ()


def test_a_runtime_that_rejects_the_key_is_an_authentication_failure(monkeypatch):
    link = ipc.Client.__new__(ipc.Client)
    link.secret, link.counter = b"k" * 32, 0
    link.sock = types.SimpleNamespace(sendall=lambda _data: None)
    failure = {"code": "auth_failed", "message": "no"}
    monkeypatch.setattr(ipc, "frame_decode", lambda _read: {"id": 1, "ok": False, "error": failure,
                                                            "mac": ipc.sign_answer(link.secret, 1, False, failure)})
    with pytest.raises(DriverError) as caught:
        link.call("status")
    assert caught.value.reason == "auth_failed"


def test_without_a_grant_nothing_is_handed_to_the_group(tmp_path, monkeypatch):
    shared = fabric.Shared(object(), "p", "c" * 64, types.SimpleNamespace(grants=types.SimpleNamespace(get=lambda *a: None)))
    monkeypatch.setattr(group, "load", lambda: {})
    kept = tmp_path / "kept"
    kept.write_bytes(b"x")
    shared._give("d" * 64, kept)
    assert not kept.exists() and shared.giving == []


def test_the_kernel_path_needs_room_for_a_joined_copy(version, monkeypatch):  # noqa: F811
    host, _whole = version
    monkeypatch.setattr(kernel_adapter.HotCopies, "build", lambda *a, **k: None)
    with pytest.raises(DriverError, match="no room"):
        kernel_adapter.KernelAdapter()._copies(host, "pin")


def test_projfs_looks_nothing_up_inside_a_file(monkeypatch):
    provider = projfs.Provider.__new__(projfs.Provider)
    provider.find = lambda _head: ("a.txt", 2)
    provider.host = types.SimpleNamespace(getattr=lambda _ino: types.SimpleNamespace(kind="file"))
    assert provider._search("a.txt\\b") is None
    monkeypatch.setattr(projfs.sys, "platform", "linux")
    assert projfs.ProjfsAdapter.__new__(projfs.ProjfsAdapter).available() is False


def test_a_refused_read_while_listing_an_archive_keeps_its_reason():
    entry, _ = entry_of(tarred({"a": b"abc"}), "x.tar")

    def refused(*_a):
        raise DriverError("access_denied", "not yours")

    with pytest.raises(DriverError) as caught:
        archives.Archives(refused).index(entry)
    assert caught.value.reason == "access_denied"


def test_a_committed_shard_counts_for_its_index(folder):  # noqa: F811
    _root, overlay, committer, _service = folder
    sub = overlay.lookup(1, "sub")
    handle = overlay.create(sub, "m.safetensors.index.json")
    overlay.write(handle, 0, json.dumps({"weight_map": {"a": "note.txt"}}).encode())
    overlay.release(handle)
    assert "sub/m.safetensors.index.json" in committer._ready(True)


def test_an_unknown_name_beside_files_is_not_an_archive_folder(repository, tmp_path):  # noqa: F811
    from av_driver.cache.service import ObjectService
    from av_driver.cache.store import Cache
    from av_driver.fs.host import MountHost
    from av_driver.io.engine import Engine

    root, _ = repository
    opened = storage.open_repository(root)
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    engine = Engine(opened.objects, cache.partial_dir())
    try:
        host = MountHost(opened.resolve("HEAD"), ObjectService(cache, engine, "t"))
        host.archives = archives.Archives(lambda *a: b"")
        with pytest.raises(DriverError):
            host.lookup(1, "nothing-here")
    finally:
        engine.close()
        cache.close()


def test_why_answers_for_a_file_of_a_data_folder(home, tmp_path):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    source = tmp_path / "folder"
    source.mkdir()
    (source / "only.txt").write_bytes(b"from the folder")
    point = home / "lake-why"
    point.mkdir()
    mounted = mounting.mount(manager, {"source": str(source), "path": str(point)})
    try:
        assert manager.why(mounted["id"], "only.txt")["file"] == "only.txt"
    finally:
        manager.unmount_all()


def test_a_data_folder_that_cannot_be_opened_or_shown_is_refused(home, tmp_path, monkeypatch):  # noqa: F811
    source = tmp_path / "folder"
    source.mkdir()
    (source / "a.txt").write_bytes(b"a")
    point = home / "refused"
    point.mkdir()
    spec = {"source": str(source), "path": str(point)}
    library = storage.data_sources()

    def closed(*_a):
        raise library.SourceError("access_denied", "not yours")

    with monkeypatch.context() as patch:
        patch.setattr(library, "open_source", closed)
        with pytest.raises(DriverError):
            mounting.mount(MountManager(FakeAdapter(), wait=5), spec)
    adapter = FakeAdapter()
    adapter.naming = "windows"
    monkeypatch.setattr(mounting.naming, "plan", lambda *a: ({}, ["a name this system cannot show"]))
    with pytest.raises(DriverError, match="cannot show"):
        mounting.mount(MountManager(adapter, wait=5), spec)


def test_a_mount_point_with_a_nul_is_refused():
    assert "NUL" in mountpoint.problem("a\0b")


def test_a_taken_inode_number_is_skipped(folder):  # noqa: F811
    _root, overlay, _committer, _service = folder
    overlay._path[len(overlay._path) + 1] = "taken"
    number = overlay._ino_for("something-new")
    assert overlay._path[number] == "something-new"


def test_a_paused_computer_answers_nobody():
    mine = peer_client.my_identity()
    served = peer_server.PeerServer(mine, peer_server.Paired(mine, "first"), "127.0.0.1", paused=lambda: True)
    served.start()
    try:
        host_, port = served.address.rsplit(":", 1)
        with socket.create_connection((host_, int(port)), timeout=10) as link:
            assert link.recv(1) == b""
    finally:
        served.stop()


def test_an_archive_with_too_many_members_gets_no_index(tmp_path, monkeypatch):
    path = tmp_path / "many.tar"
    path.write_bytes(tarred({"a": b"1"}))
    monkeypatch.setattr(blocklist, "MEMBERS", 0)
    assert blocklist.archive_index(path) is None


def test_company_driver_rules_are_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(company_rules, "_call", lambda context, what, method, path, **k: sent.append(k.get("json")) or {})
    result = CliRunner().invoke(main.cli, ["policy", "company", "set", "--driver-cache-gb", "5", "--driver-audit"])
    assert result.exit_code == 0, result.output
    assert sent[0]["rules"]["driver"] == {"audit_mounts": True, "cache_gb": 5}


def test_a_job_command_closes_the_repository_it_opened(monkeypatch):
    from av_sdk import driver_repo

    closed = []
    opened = types.SimpleNamespace(close=lambda: closed.append(1))
    monkeypatch.setattr(driver_repo, "open_spec", lambda _spec: (opened, "scope"))
    assert driver_group._with_repository("r", lambda opened_, scope: scope) == "scope" and closed == [1]


def test_a_signed_receipt_needs_a_key(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "receipt", lambda _target: {"repository": str(tmp_path / "gone")})
    result = CliRunner().invoke(main.cli, ["fs", "receipt", "m", "--sign"])
    assert result.exit_code != 0 and "signing key" in result.output


def test_the_objects_of_a_commit_include_the_list_of_a_whole_file(tmp_path, monkeypatch):
    commit = "c" * 64
    (tmp_path / ".av" / "commits").mkdir(parents=True)
    (tmp_path / ".av" / "commits" / f"{commit}.json").write_text("{}")
    entry = FileEntry("f", 1, "h" * 64, "data", "whole", (Piece("p" * 64, 0, 1, "f"),), blocks="b" * 64)
    monkeypatch.setattr(storage, "snapshot_from_commit", lambda *a, **k: Snapshot(commit, "c", 0.0, {"f": entry}))
    holder = storage.Repository.__new__(storage.Repository)
    holder.root = tmp_path
    assert holder.commit_digests(commit) == {"p" * 64, "b" * 64}


def test_the_benchmark_stops_on_a_failing_command_or_a_wrong_copy(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="failed"):
        workloads.av(tmp_path, "no-such-command")
    out = []
    versions = types.SimpleNamespace(resolve=lambda _ref: types.SimpleNamespace(files={"f": FileEntry(
        "f", 1, "h" * 64, "data", "whole", (Piece("p" * 64, 0, 1, "f"),))}), objects=types.SimpleNamespace(read=lambda *a: iter([b"x"])))
    monkeypatch.setattr(storage, "verify_file", lambda *a: out.append(1) and False)
    with pytest.raises(RuntimeError, match="hash"):
        workloads.materialise(versions, ["f"], tmp_path / "out")

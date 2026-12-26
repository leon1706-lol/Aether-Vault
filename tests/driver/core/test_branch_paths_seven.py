"""Refusals and fall-backs of the data, archive, address, checkpoint and mount code that the other tests pass by."""
from __future__ import annotations

import json
import os
import struct
import tarfile
import zipfile
from types import SimpleNamespace

import pytest

from av_driver import addresses
from av_driver.cache.ranged import RangedReader
from av_driver.data.safetensors import open_tensors
from av_driver.errors import DriverError
from av_driver.fs import archives, checkpoints
from av_driver.fs.manager import MountManager
from av_driver.lake import mounting
from av_driver.rules import guarantee
from av_sdk import storage

from ..filesystem.test_archives import entry_of, tarred, zipped
from ..filesystem.test_checkpoints import folder, model, put  # noqa: F401
from ..filesystem.test_history import repository  # noqa: F401
from ..filesystem.test_manager import FakeAdapter, home, spec  # noqa: F401
from ..filesystem.test_manager import repo as mounted_repo  # noqa: F401
from ..stubregistry import StubRegistry
from .test_addresses import project, run  # noqa: F401


def test_complete_never_trusts_the_stamp_alone():
    assert guarantee.verify_level(guarantee.COMPLETE, "stamp") == "session"
    assert guarantee.verify_level(guarantee.COMPLETE, "always") == "always"


def test_a_stored_index_that_cannot_be_read_is_not_an_error():
    def gone(*args):
        raise storage.StorageError("validation", "gone", "not_found")

    assert RangedReader.stored_index(SimpleNamespace(service=SimpleNamespace(get=gone)), "a" * 64, 1, "b" * 64, "gguf") is None


def test_layers_that_are_not_the_headers_tensors_are_refused():
    header = json.dumps({"w": {"dtype": "U8", "shape": [2], "data_offsets": [0, 2]}}).encode()
    data = struct.pack("<Q", len(header)) + header + b"ab"
    pieces = (storage.Piece("h" * 64, 0, len(data) - 2), storage.Piece("t" * 64, len(data) - 2, 1), storage.Piece("u" * 64, len(data) - 1, 1))
    entry = storage.FileEntry("m.safetensors", len(data), "f" * 64, "model", "layered", pieces)
    at = {p.digest: p.offset for p in pieces}
    with pytest.raises(DriverError, match="stored layers are not the tensors"):
        open_tensors(storage.Snapshot(commit="c" * 64, requested="main", timestamp=0.0, files={"m.safetensors": entry}), "m.safetensors",
                     lambda digest, size, offset, length: data[at[digest] + offset:at[digest] + offset + length])


def test_the_digest_of_a_whole_layered_file_opens_it_and_a_version_closes_itself(project, monkeypatch):  # noqa: F811
    import numpy
    from safetensors.numpy import save_file

    repo, _name, _commit = project
    save_file({"w": numpy.zeros(400_000, dtype="float32"), "v": numpy.ones(200_000, dtype="int64")}, str(repo / "big.safetensors"))
    run("config", "1")  # files from 1 MB on are stored layer by layer
    run("add", "big.safetensors")
    run("commit", "-m", "big", "--no-upload")
    entry = storage.open_repository(repo).resolve("HEAD").files["big.safetensors"]
    assert len(entry.pieces) > 1
    # a registry answers with a version's files, so the hash of a whole file is found even though no object has it
    monkeypatch.setattr(addresses, "_open", lambda spec: (storage.open_repository(repo), "remote:test"))
    opened = addresses.open_address(f"av://@sha256:{entry.hash}", repo="remote://demo", ref="HEAD")
    assert opened.entry.hash == entry.hash and len(opened.entry.pieces) > 1
    with opened.version as version:
        assert version is opened.version


def test_a_refusal_while_an_archive_is_read_is_passed_on_unchanged():
    def refused(*args):
        raise DriverError("access_denied", "not yours")

    entry = storage.FileEntry("x.zip", 100, "1" * 64, "", "whole", ())
    with pytest.raises(DriverError, match="not yours"):
        archives.Archives(refused).index(entry)


def test_sparse_members_are_refused(monkeypatch):
    real = tarfile.TarFile.next

    def sparse(self):
        member = real(self)
        if member is not None:
            member.sparse = [(0, 1)]
        return member

    entry, found = entry_of(tarred({"a": b"abc"}), "x.tar")
    monkeypatch.setattr(tarfile.TarFile, "next", sparse)
    with pytest.raises(DriverError, match="sparse"):
        found.index(entry)


def test_a_member_whose_bytes_stop_early_is_an_error():
    entry, found = entry_of(zipped({"a": os.urandom(50_000)}, zipfile.ZIP_DEFLATED), "x.zip")
    member = found.index(entry).members[("a",)]
    real = found._read
    start = None

    def short(e, offset, length):
        nonlocal start
        if length <= 64:  # the local header
            return real(e, offset, length)
        if start is None:
            start = offset
            return real(e, offset, 10)
        return b""

    found._read = short
    with pytest.raises(DriverError, match="ends early"):
        found.read(entry, member, 0, 50_000)


def test_checkpoint_branches_are_flat_and_a_refused_branch_keeps_the_files(folder):  # noqa: F811
    root, overlay, committer, _ = folder
    assert "flat" in checkpoints.refusal(storage.open_repository(root), "a/b")
    put(overlay, "w.bin", b"weights")
    bad = checkpoints.Committer(overlay, str(root), "main", settle=0.0)
    assert bad.run_once() is None and "never committed" in bad.status()["last_error"]
    assert overlay.diff()["added"] == ["w.bin"]


def test_a_checkpoint_the_engine_calls_unchanged_is_nothing_to_report(folder, monkeypatch):  # noqa: F811
    _root, overlay, committer, _ = folder
    put(overlay, "w.bin", b"weights")

    def same(*args, **kwargs):
        raise storage.StorageError("nothing_to_commit", "nothing to commit", "nothing_to_commit")

    monkeypatch.setattr(storage, "commit_changes", same)
    assert committer.run_once() is None and committer.status()["last_error"] is None


def test_a_shard_already_committed_counts_as_present(folder):  # noqa: F811
    _root, overlay, committer, _ = folder
    index = json.dumps({"weight_map": {"a": "m-1.safetensors", "b": "m-2.safetensors"}}).encode()
    put(overlay, "m.safetensors.index.json", index)
    put(overlay, "m-1.safetensors", model(b"one"))
    put(overlay, "m-2.safetensors", model(b"two"))
    first = committer.run_once()
    assert first
    handle = overlay.open(overlay.lookup(1, "m-1.safetensors"), 0o2 | 0o1000)
    overlay.write(handle, 0, model(b"new"))
    overlay.release(handle)
    assert committer.run_once() not in (None, first)


def test_an_inode_already_taken_is_skipped(folder):  # noqa: F811
    _root, overlay, _committer, _ = folder
    taken = len(overlay._path) + 1
    overlay._path[taken] = "somebody"
    assert overlay._ino_for("brand-new") == taken + 1


def test_a_host_without_the_unlisted_folder_does_not_find_it(folder):  # noqa: F811
    from av_driver.fs.host import MEMBER

    _root, overlay, _committer, _ = folder
    overlay.provenance_folder = False
    assert overlay._virtual(1, ".av-provenance") is None
    overlay.archives = archives.Archives(lambda *a: b"")
    assert overlay._inside(MEMBER + 12345, "x") is None


def test_two_mounts_racing_for_one_name_are_still_told_apart(home, mounted_repo, monkeypatch):  # noqa: F811
    """The check before anything is touched can be passed by two at once; the one under the lock then answers."""
    manager = MountManager(FakeAdapter(), wait=5)
    manager.mount(spec(home, mounted_repo))
    monkeypatch.setattr(manager, "_not_over_own_mount", lambda *a: None)
    with pytest.raises(DriverError, match="already mounted"):
        manager.mount(spec(home, mounted_repo, name="m"))
    manager.unmount_all()


def test_strict_refuses_a_registry_commit_that_cannot_be_hashed_again(home, mounted_repo):  # noqa: F811
    registry = StubRegistry(mounted_repo)
    registry.drop_payload = True
    try:
        request = spec(home, mounted_repo, guarantee="strict", allow_unverified_commit=True)
        request["repo"] = {"kind": "remote", "url": registry.url, "project": "demo"}
        request["ref"] = "main"
        with pytest.raises(DriverError, match="cannot be verified: not with --guarantee strict"):
            MountManager(FakeAdapter(), wait=5).mount(request)
    finally:
        registry.stop()


def test_an_unnamed_overlay_gets_its_own_folder_and_adopt_replaces_a_branch(home, mounted_repo, tmp_path):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    point = home / "unnamed"
    point.mkdir()
    record = manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(mounted_repo)}, "mode": "overlay"})
    assert record["path"] == str(point)
    manager.unmount_all()

    source = tmp_path / "folder"
    source.mkdir()
    (source / "only.txt").write_bytes(b"from the folder")
    mounted = mounting.mount(manager, {"source": str(source), "path": str(point)})
    with pytest.raises(DriverError):  # a file the source does not have: the reads of it were never slow
        manager.why(mounted["id"], "no/such/file")
    first = manager.adopt(mounted["id"], str(mounted_repo), "one", branch="taken")
    (source / "only.txt").write_bytes(b"changed")
    manager.unmount_all()
    again = mounting.mount(manager, {"source": str(source), "path": str(point)})
    second = manager.adopt(again["id"], str(mounted_repo), "two", branch="taken")
    files = storage.open_repository(mounted_repo).resolve(second["commit"]).files
    assert second["commit"] != first["commit"] and sorted(files) == ["only.txt"]
    manager.unmount_all()

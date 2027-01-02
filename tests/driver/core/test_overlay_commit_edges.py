"""The less travelled paths of the overlay's commit writer, its CLI verbs and the lists and ranges they rely on."""
from __future__ import annotations

import hashlib
import json
import os
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from av_engine import objstore
from av_engine import blocklist
from av_engine import mergeflow
from av_sdk import driver_repo
from av_areas.system.command import fs as cmd_fs
from av_cli.main import cli
from av_sdk import storage
from tests.test_blocklist import MIB, big_repo  # noqa: F401  (fixture)
from tests.driver.core.test_commit_changes import av, project, tree_of  # noqa: F401  (fixture)
from tests.driver.core.test_storage_contract import stub, vault  # noqa: F401  (fixtures)
from _engine_patch import patch_engine  # noqa: E402

MOUNT = {"id": "abc", "name": "work", "path": "/mnt/work", "repo": "/repo", "commit": "a" * 64, "mode": "overlay", "adapter": "fuse3",
         "open_files": 1}


def fs(monkeypatch, api, *args, json_mode=False):
    monkeypatch.setattr(cmd_fs, "require_driver", lambda: api)
    return CliRunner().invoke(cli, (["--output", "json"] if json_mode else []) + ["fs", *args])


def test_the_mount_verbs_show_what_the_driver_reports(monkeypatch):
    empty = {"added": [], "modified": [], "removed": []}
    changed = {"added": ["n"], "modified": ["m"], "removed": ["r"]}
    api = SimpleNamespace(
        unmount=lambda target, discard: {"path": "/mnt/work"}, mounts=lambda: [MOUNT], overlay_diff=lambda target: changed,
        overlay_commit=lambda *a: {"commit": "b" * 64, "branch": "overlay-work"}, overlay_discard=lambda target: {"path": "/mnt/work"})
    assert "Unmounted /mnt/work" in fs(monkeypatch, api, "unmount", "work").output
    assert "(1 open)" in fs(monkeypatch, api, "mounts").output
    for target in ("work", "abc"):
        assert "1 open" in fs(monkeypatch, api, "status", target).output
    assert "/mnt/work: /repo" in fs(monkeypatch, api, "status").output
    assert fs(monkeypatch, api, "status", "other").exit_code == 15
    out = fs(monkeypatch, api, "diff", "work").output
    assert "+ n" in out and "~ m" in out and "- r" in out
    assert "[bbbbbbb] m  ->  overlay-work" in fs(monkeypatch, api, "commit", "work", "-m", "m").output
    refused = fs(monkeypatch, api, "discard", "work")
    assert refused.exit_code == 15 and "3 change(s)" in refused.output
    assert "Discarded the changes in /mnt/work" in fs(monkeypatch, api, "discard", "work", "--yes").output
    nothing = SimpleNamespace(mounts=lambda: [], overlay_diff=lambda target: empty)
    assert "Nothing is mounted." in fs(monkeypatch, nothing, "mounts").output
    assert "Nothing is mounted." in fs(monkeypatch, nothing, "status").output
    assert "No changes." in fs(monkeypatch, nothing, "diff", "work").output


def test_commit_refuses_during_a_merge_and_bad_sources(project, tmp_path, monkeypatch):  # noqa: F811
    repo, repository = project
    base = repository.resolve("HEAD").commit
    new = tmp_path / "n"
    new.write_bytes(b"x")
    with monkeypatch.context() as patched:
        patched.setattr(mergeflow, "in_progress", lambda root: True)
        with pytest.raises(storage.StorageError):
            storage.commit_changes(repository, base, "side", {"n": new}, "m")
    with pytest.raises(storage.StorageError):
        storage.commit_changes(repository, base, "side", {"z": {"__base_entry__": "gone"}}, "m")
    pointer = tmp_path / "p.av-pointer"
    pointer.write_text(json.dumps({"version": 1, "hash": "0" * 64, "size": 3}))
    patch_engine(monkeypatch, "_compute_stage_result", lambda *a, **k: None)
    with pytest.raises(storage.StorageError):
        storage.commit_changes(repository, base, "side", {"p": pointer}, "m")


def test_a_renamed_base_file_keeps_its_entry_and_the_run_is_recorded(project, monkeypatch):  # noqa: F811
    repo, repository = project
    base = repository.resolve("HEAD").commit
    monkeypatch.setenv("AV_RUN_ID", "sweep-1")
    done = storage.commit_changes(repository, base, "side", {"c.txt": {"__base_entry__": "a.txt"}, "a.txt": None}, "rename")
    tree = tree_of(repo, done.commit)
    assert tree["c.txt"] == tree_of(repo, base)["a.txt"] and "a.txt" not in tree
    data = json.loads((repo / ".av" / "commits" / f"{done.commit}.json").read_text())
    assert data["run_id"] == "sweep-1" and "run:sweep-1" in data["tags"]


def test_restoring_a_version_keeps_its_checksum_list(big_repo):  # noqa: F811
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    av("add", "w.dat")
    av("commit", "-m", "big", "--no-upload")
    listed = json.loads((big_repo / ".av" / "index").read_text())["entries"]["w.dat"]["blocks"]
    start = (big_repo / ".av" / "HEAD").read_text().strip().split("refs/heads/")[1]
    av("checkout", "-b", "other")
    (big_repo / "w.dat").write_bytes(b"cd")
    av("add", "w.dat")
    av("commit", "-m", "small", "--no-upload")
    av("checkout", start)
    assert json.loads((big_repo / ".av" / "index").read_text())["entries"]["w.dat"]["blocks"] == listed


def test_fsck_reports_lists_that_are_missing_or_unreadable(big_repo, monkeypatch):  # noqa: F811
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    av("add", "w.dat")
    av("commit", "-m", "big", "--no-upload")
    tree = json.loads(next((big_repo / ".av" / "commits").glob("*.json")).read_text())["tree"]
    listed = tree["w.dat"]["blocks"]
    report = blocklist.check_lists(big_repo, [tree, {"odd": "not an entry"}])
    assert report["checked"] == 1 and not report["missing"] and not report["invalid"]

    def unreadable(path):
        raise OSError("disk")

    with monkeypatch.context() as patched:
        patched.setattr(objstore, "iter_object", unreadable)
        assert blocklist.check_lists(big_repo, [tree])["invalid"][0]["id"] == listed
    objstore.object_file(big_repo, listed).unlink()
    assert "1 checksum list(s) missing" in CliRunner().invoke(cli, ["fsck"]).output


def test_a_remote_spec_names_the_project_and_needs_a_remote(tmp_path, monkeypatch):
    patch_engine(monkeypatch, "resolve_remote", lambda root, cfg, name=None: (None, None))
    with pytest.raises(storage.StorageError) as caught:
        driver_repo.remote_spec("remote://", tmp_path)
    assert caught.value.reason == "bad_remote"
    with pytest.raises(storage.StorageError) as caught:
        driver_repo.remote_spec("remote://demo", tmp_path)
    assert caught.value.reason == "no_remote"
    patch_engine(monkeypatch, "resolve_remote", lambda root, cfg, name=None: (f"http://{name or 'origin'}", "tok"))
    assert driver_repo.remote_spec("remote://team/demo", tmp_path) == {"kind": "remote", "url": "http://team", "project": "demo", "token": "tok"}
    assert driver_repo.remote_spec("some/folder", tmp_path) is None


def test_a_range_past_the_end_is_empty_and_a_dead_registry_is_a_network_error(vault, stub, monkeypatch):  # noqa: F811
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    with storage.open_remote(stub.url, "demo") as remote:
        stub.status_for_objects = 416
        assert list(remote.client.open_object(digest, 10, 20)) == []
        stub.status_for_objects = 0

        def gone(*a, **k):
            raise requests.exceptions.ConnectionError("down")

        monkeypatch.setattr(remote.client.session, "get", gone)
        from av_engine.exceptions import NetworkError

        with pytest.raises(NetworkError):
            list(remote.client.open_object(hashlib.sha256(b"x").hexdigest()))


def test_stored_objects_hash_in_blocks_with_a_short_tail(tmp_path):
    stored = tmp_path / "object"
    stored.write_bytes(b"0123456789")
    assert blocklist._block_hashes(stored, 4) == [hashlib.sha256(part).hexdigest() for part in (b"0123", b"4567", b"89")]


def test_a_mount_that_works_says_where(monkeypatch, tmp_path):
    api = SimpleNamespace(mount=lambda path, root, **options: {"path": path})
    out = fs(monkeypatch, api, "mount", str(tmp_path / "m"), "--repo", str(tmp_path))
    assert out.exit_code == 0 and "Mounted " in out.output


def test_a_registry_that_is_restoring_is_a_network_error(vault, stub):  # noqa: F811
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    with storage.open_remote(stub.url, "demo") as remote:
        stub.status_for_objects = 503
        from av_engine.exceptions import NetworkError

        with pytest.raises(NetworkError):
            list(remote.client.open_object(digest))
        stub.status_for_objects = 0

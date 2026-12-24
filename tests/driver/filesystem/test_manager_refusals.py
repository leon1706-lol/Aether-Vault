"""Every mount the manager refuses, with the reason it gives."""
from __future__ import annotations

import pytest

from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager, open_repo
from av_sdk import storage

from .test_manager import FakeAdapter, home, repo, spec  # noqa: F401  (fixtures)


class ReadOnlyAdapter(FakeAdapter):
    name = "readonly"
    writable = False


def refused(manager, request, says):
    with pytest.raises(DriverError, match=says):
        manager.mount(request)
    assert manager.count() == 0


def test_combinations_the_manager_refuses(home, repo):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    base = spec(home, repo)
    for extra, says in (({"diff": "a..b", "mode": "overlay"}, "two versions, read-only"),
                        ({"all_versions": True, "mode": "overlay"}, "every version is read-only"),
                        ({"layout": "huggingface", "all_versions": True}, "--layout shows one version"),
                        ({"archives": True, "all_versions": True}, "--archives needs"),
                        ({"mode": "writeback", "guarantee": "offline"}, "cannot be combined with --guarantee offline"),
                        ({"mode": "writeback", "diff": "a..b"}, "shows one branch"),
                        ({"mode": "writeback"}, "needs --ref with a branch name"),
                        ({"mode": "writeback", "ref": "nothing"}, "needs --ref with a branch name"),
                        ({"mode": "writeback", "ref": "main"}, "is checked out")):
        refused(manager, {**base, **extra}, says)
    with pytest.raises(DriverError, match="needs a local repository"):
        manager_mod._writeback_branch(base, None, {"kind": "remote"}, "on-demand")
    refused(MountManager(ReadOnlyAdapter(), wait=5), {**base, "mode": "overlay"}, "mounts are read-only")
    refused(MountManager(ReadOnlyAdapter(), wait=5), {**base, "checkpoints": "train"}, "read-only")
    refused(manager, {**base, "checkpoints": "main"}, ".")


def test_a_protected_branch_is_written_back_only_when_allowed(home, repo, monkeypatch):  # noqa: F811
    local = storage.open_repository(repo)
    head = local.resolve("HEAD").commit
    for name in ("release", "side"):
        local.point_new_branch(name, head)
    from av_driver.fs import checkpoints

    monkeypatch.setattr(checkpoints, "PROTECTED", ("release",))
    manager = MountManager(FakeAdapter(), wait=5)
    base = {**spec(home, repo), "mode": "writeback", "ref": "release"}
    refused(manager, base, "needs --allow-protected")

    def unreachable(self):
        raise storage.StorageError("unreachable_queued", "down")

    monkeypatch.setattr(storage.Repository, "driver_policy", unreachable)
    refused(manager, {**base, "allow_protected": True}, "cannot be asked")
    monkeypatch.setattr(storage.Repository, "driver_policy", lambda self: {"modes": ["read-only"]})
    refused(manager, {**base, "ref": "side"}, "do not allow write-back")


def test_what_only_some_mounts_can_do(home, repo):  # noqa: F811
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount(spec(home, repo))
    with pytest.raises(DriverError, match="already mounted"):
        manager.refusals(spec(home, repo))
    with pytest.raises(DriverError, match="not a write-back"):
        manager.sync("m")
    with pytest.raises(DriverError, match="read-only: restore points"):
        manager.restore_points("m")
    with pytest.raises(DriverError, match="adopt is for data folders"):
        manager.adopt("m", str(repo), "x")
    assert manager.responsive() == 1 and manager.record("m")["id"] == record["id"]
    assert manager.receipt("m")["mount"] == record["id"]
    refreshed = manager.refresh("m")
    assert refreshed["changed_pieces"] == 0 and refreshed["previous_commit"] == record["commit"]
    handle = adapter.hosts[record["path"]].open(adapter.hosts[record["path"]].lookup(1, "a.txt"))
    with pytest.raises(DriverError, match="are open"):
        manager.refresh("m")
    adapter.hosts[record["path"]].release(handle)
    manager.unmount("m")


def test_restore_points_of_an_editable_folder_and_a_full_disk(home, repo, monkeypatch, capsys):  # noqa: F811
    adapter = FakeAdapter()
    manager = MountManager(adapter, wait=5)
    record = manager.mount({**spec(home, repo), "mode": "overlay"})
    with pytest.raises(DriverError, match="has changes"):
        host = adapter.hosts[record["path"]]
        handle = host.create(1, "new.txt")
        host.write(handle, 0, b"x")
        host.release(handle)
        manager.refresh("m")
    with pytest.raises(DriverError, match="unknown restore point action"):
        manager.restore_points("m", "erase")
    made = manager.restore_points("m", "create")["points"]
    manager.restore_points("m", "restore", int(made[-1]["id"]))

    def full(reason):
        raise OSError("disk full")

    monkeypatch.setattr(host, "save_point", full)
    manager.tick(now=host.last_point + 10**6)
    assert "disk full" in capsys.readouterr().err
    manager.tick(now=host.last_point)
    monkeypatch.undo()
    host.keeps_changes = True
    manager.unmount_all()
    assert manager.count() == 0


def test_a_kind_of_repository_that_does_not_exist():
    with pytest.raises(DriverError, match="local folder or a registry"):
        open_repo({})


def test_a_driver_test_repository_never_names_the_developers_registry(home, repo):  # noqa: F811
    assert b"127.0.0.1:9" in (repo / ".av" / "config").read_bytes()

"""What the mount manager refuses, and what it does for a company that records mounts."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from av_driver.errors import DriverError
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager, open_repo
from av_sdk import storage

from tests.driver.filesystem.test_manager import FakeAdapter, home, repo, spec  # noqa: F401


def refused(reason, call):
    with pytest.raises(DriverError) as caught:
        call()
    assert caught.value.reason == reason, caught.value
    return str(caught.value)


def test_a_registry_project_is_opened_with_its_own_reader_scope(monkeypatch):
    remote = SimpleNamespace(project_id="p1")
    monkeypatch.setattr(storage, "open_remote", lambda url, project, token: remote)
    monkeypatch.setattr(storage, "reader_scope", lambda url, project, token: f"{url}|{project}|{token}")
    assert open_repo({"kind": "remote", "url": "u", "project": "n", "token": "t"}) == (remote, "u|p1|t")
    refused("validation", lambda: open_repo({"kind": "other"}))


def test_adapters_that_cannot_write_or_are_missing_are_said_so(home, repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manager_mod, "default_adapter", lambda name=None: None)
    refused("driver_required", lambda: MountManager().mount(spec(home, repo)))
    reader = FakeAdapter()
    reader.writable = False
    manager = MountManager(reader, wait=5)
    refused("mount_failed", lambda: manager.mount(spec(home, repo, mode="overlay")))
    refused("mount_failed", lambda: manager.mount(spec(home, repo, checkpoints="runs/a")))


def test_what_a_mount_option_needs(home, repo, monkeypatch):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    monkeypatch.setattr(storage, "open_remote", lambda *a: SimpleNamespace(project_id="p"))
    monkeypatch.setattr(storage, "reader_scope", lambda *a: "s")
    remote = {**spec(home, repo), "repo": {"kind": "remote", "url": "u", "project": "n"}, "checkpoints": "runs/a"}
    refused("validation", lambda: manager.mount(remote))


def test_a_busy_mount_table_is_not_waited_for_for_ever():
    manager = MountManager(FakeAdapter(), wait=1)
    manager._lock = SimpleNamespace(acquire=lambda timeout: False)
    assert manager.responsive(0.01) is None


def test_company_rules_cap_the_bandwidth_and_mounts_are_reported(home, repo, monkeypatch):  # noqa: F811
    real = manager_mod.open_repo
    events = []

    class Company:
        def __init__(self, local):
            self.local = local

        def __getattr__(self, name):
            return getattr(self.local, name)

        def resolve(self, ref, allow_unverified=False):
            return self.local.resolve(ref)

        def driver_policy(self):
            return {"bandwidth_mbps": 8, "audit_mounts": True}

        def driver_event(self, event):
            events.append(event["event"])

        def renew(self, credential):
            events.append(credential)

    def company(_repo):
        local, scope = real({"kind": "local", "root": str(repo)})
        return Company(local), scope

    monkeypatch.setattr(manager_mod, "open_repo", company)
    monkeypatch.setattr(manager_mod, "source_of", lambda repository, fetch: repository.local.objects)
    monkeypatch.setattr(manager_mod.cluster, "around", lambda objects, *a: objects)
    monkeypatch.setattr(manager_mod.fabric, "around", lambda objects, *a: objects)
    manager = MountManager(FakeAdapter(), wait=5)
    record = manager.mount({**spec(home, repo), "repo": {"kind": "remote", "url": "u", "project": "n"}, "shared": True})
    mounted = manager._find("m")
    assert record["audited"] and mounted.host.shared and mounted.engine.limiter is not None
    manager.renew("m", "fresh")
    manager.unmount("m")
    assert events == ["mount", "fresh", "unmount"]


def test_complete_needs_room_for_every_piece():
    piece = SimpleNamespace(digest="a" * 64, size=100)
    snapshot = SimpleNamespace(files={"f": SimpleNamespace(pieces=[piece])})
    service = SimpleNamespace(cache=SimpleNamespace(budget=10))
    refused("mount_failed", lambda: manager_mod._hold(snapshot, service, "pin"))


class Branches:
    def __init__(self, rules=None, fails=False):
        self.rules, self.fails = rules, fails

    def follow(self, branch):
        return SimpleNamespace(local=branch)

    def current_branch(self):
        return "other"

    def frozen(self):
        return False, ""

    def driver_policy(self):
        if self.fails:
            raise storage.StorageError("validation", "unreachable", "remote_error")
        return self.rules


@pytest.mark.parametrize("ref,rules,fails,allowed", [
    ("main", None, True, False),  # protected, and the company cannot be asked
    ("work", None, True, True),
    ("work", {"modes": ["read-only"]}, False, False),
    ("main", {"modes": ["writeback"]}, False, False),
    ("main", {"protected_writeback": True}, False, True),
])
def test_write_back_follows_the_company(ref, rules, fails, allowed):
    spec_ = {"ref": ref, "allow_protected": True}
    call = lambda: manager_mod._writeback_branch(spec_, Branches(rules, fails), {"kind": "local"}, "on-demand")  # noqa: E731
    if allowed:
        assert call() == ref
    else:
        refused("access_denied", call)


def test_committing_and_adopting_report_what_is_wrong(home, repo, monkeypatch):  # noqa: F811
    manager = MountManager(FakeAdapter(), wait=5)
    manager.mount(spec(home, repo, mode="overlay"))
    host = manager._find("m").host
    handle = host.create(1, "new.txt")
    host.write(handle, 0, b"hi")
    host.release(handle)

    def moved(*_a, **_k):
        raise storage.StorageError("validation", "moved", "branch_moved")

    monkeypatch.setattr(storage, "commit_changes", moved)
    refused("branch_moved", lambda: manager.commit("m", "x"))

    def broken(*_a, **_k):
        raise storage.StorageError("validation", "disk", "other")

    monkeypatch.setattr(storage, "commit_changes", broken)
    with pytest.raises(storage.StorageError):
        manager.commit("m", "x")
    refused("validation", lambda: manager.adopt("m", str(repo), "x"))
    mounted = manager._find("m")
    kept, mounted.repository = mounted.repository, None
    refused("validation", lambda: manager.adopt("m", str(repo), "x"))  # the commit itself fails
    mounted.repository = kept
    refused("not_found", lambda: manager.why("m", "nothing"))
    manager.unmount("m", discard=True)


def test_unmounting_all_ignores_one_that_fails(monkeypatch):
    manager = MountManager(FakeAdapter(), wait=1)
    manager._mounted["x"] = SimpleNamespace(host=None, record={"id": "x"})

    def fail(key):
        raise DriverError("validation", "busy")

    monkeypatch.setattr(manager, "unmount", fail)
    manager.unmount_all()

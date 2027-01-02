"""The storage contract when the registry answers wrongly, or a replayed change cannot be committed."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from av_engine import client as client_mod
from av_engine import merge
from av_engine import sync
from av_cli.main import cli
from av_sdk import storage
from _engine_patch import patch_engine  # noqa: E402

TIP = "a" * 64


@pytest.fixture
def repository(repo):
    pytest.importorskip("aether_core")
    (repo / "a.txt").write_text("alpha")
    for args in (["add", "."], ["commit", "-m", "start", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return storage.open_repository(repo)


def registry(monkeypatch, **answers):
    fake = SimpleNamespace(server_available=lambda: True, **answers)
    monkeypatch.setattr(client_mod, "VaultClient", lambda *args: fake)


def test_a_registry_that_answers_wrongly(repository, monkeypatch):
    registry(monkeypatch, get_ref=lambda name: "short")
    with pytest.raises(storage.StorageError, match="names no commit"):
        repository.follow("main")
    registry(monkeypatch, get_ref=lambda name: TIP, get_commit=lambda commit: None)
    assert repository.follow("main").online is False

    def broken(name):
        raise ConnectionError("reset")

    registry(monkeypatch, get_ref=broken)
    with pytest.raises(storage.StorageError):
        repository.follow("main")

    def refused(*args):
        raise ConnectionError("reset")

    patch_engine(monkeypatch, "flush_pending_push", refused)
    with pytest.raises(storage.StorageError):
        repository.push_queued()


def test_branches_and_commits_that_are_not_there(repository):
    head = repository.resolve("HEAD").commit
    with pytest.raises(storage.StorageError, match="exists"):
        repository.point_new_branch("main", head)
    with pytest.raises(storage.StorageError, match="not in this repository"):
        repository.changed_paths(None, TIP)
    assert repository.reconcile("nothing", head, "aside", "m").conflict is False
    with pytest.raises(storage.StorageError, match="not a remote"):
        storage.remote_spec("elsewhere")


@pytest.mark.parametrize("reason", ["nothing_to_commit", "unavailable"])
def test_a_replay_that_cannot_be_committed_keeps_our_side(repository, monkeypatch, reason):
    local = repository.branches()["main"]
    queued, pointed = [{"commit_hash": local, "ref_name": "p/main"}], []
    monkeypatch.setattr(sync, "is_ancestor", lambda load, a, b: False)
    monkeypatch.setattr(sync, "load_local_commit", lambda root, commit: {"parents": [], "tree": {}})
    monkeypatch.setattr(merge, "find_merge_base", lambda load, a, b: None)
    patch_engine(monkeypatch, "load_pending_push", lambda root: list(queued))
    patch_engine(monkeypatch, "remove_pending_push", lambda root, gone: queued.clear())
    patch_engine(monkeypatch, "queue_pending_push", lambda root, commit, ref: queued.append({"commit_hash": commit}))
    monkeypatch.setattr(type(repository), "_point", lambda self, branch, commit: pointed.append(commit))

    def fail(*args, **kwargs):
        raise storage.StorageError("validation", "no", reason)

    monkeypatch.setattr(storage, "commit_changes", fail)
    if reason == "nothing_to_commit":
        assert repository.reconcile("main", TIP, "aside", "m").tip == TIP
    else:
        with pytest.raises(storage.StorageError):
            repository.reconcile("main", TIP, "aside", "m")
        assert pointed == [TIP, local] and queued == [{"commit_hash": local}]


def test_a_repository_without_a_registry_has_no_company_rules(repository, monkeypatch):
    patch_engine(monkeypatch, "configured_remote", lambda config: None)
    assert repository.driver_policy() == {}

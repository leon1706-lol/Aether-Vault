"""The commit journal: one fsync per commit, recovery after a crash, and checkpoints before other writes."""
from __future__ import annotations

import json
import os

import pytest

from python.av_engine import journal
from python.av_cli import core
from python.av_engine.index import Index
from _engine_patch import patch_engine  # noqa: E402


def commit(repo, av, name, content, message=None):
    (repo / name).write_bytes(content)
    av("add", name)
    return av.json("commit", "-m", message or name)["data"]["hash"]


def tip(repo):
    return (repo / ".av" / "refs" / "heads" / "main").read_text().strip()


def count_fsyncs(monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append(fd), real(fd))[1])
    return calls


def test_a_commit_costs_one_fsync(repo, av, monkeypatch):
    # Counted on the Python writer; the C++ one flushes only the journal too (commit_writer.cpp).
    patch_engine(monkeypatch, "_persist_natively", lambda *args: False)
    (repo / "a").write_text("a")
    av("add", "a")
    calls = count_fsyncs(monkeypatch)
    av("commit", "-m", "one")
    assert len(calls) == 1 and journal.pending(repo)
    assert [r["commit"]["hash"] for r in journal.read(repo)] == [tip(repo)]


def lose(repo, *names):
    """What a power cut can do to files that were written without fsync."""
    for name in names:
        (repo / ".av" / name).write_bytes(b"")


@pytest.mark.parametrize("remote", [False, True])
def test_an_unapplied_commit_is_rebuilt_from_the_journal(repo, av, remote):
    if remote:
        av("remote", "add", "origin", "http://registry.invalid")
    first = commit(repo, av, "a", b"a")
    second = commit(repo, av, "b", b"b")
    assert [r["commit"]["hash"] for r in journal.read(repo)] == [first, second]
    lose(repo, f"commits/{first}.json", f"commits/{second}.json", "index", "refs/heads/main")
    if remote:
        lose(repo, "pending_push")
    assert journal.recover(repo) == 2
    assert tip(repo) == second
    assert json.loads((repo / ".av" / "commits" / f"{second}.json").read_text())["parents"] == [first]
    assert sorted(Index(repo).entries) == ["a", "b"] and not Index(repo).get_staged_entries()
    if remote:
        assert [e["commit_hash"] for e in core.load_pending_push(repo)] == [first, second]
    state = av.json("status")["data"]
    assert state["deleted"] == [] and state["untracked"] == []


def test_the_staged_flags_of_an_unapplied_index_are_cleared(repo, av):
    (repo / "a").write_text("a")
    av("add", "a")
    before = (repo / ".av" / "index").read_bytes()
    av("commit", "-m", "one")
    (repo / ".av" / "index").write_bytes(before)  # the index write never reached the disk
    journal.recover(repo)
    assert not Index(repo).get_staged_entries()


def test_a_staged_removal_is_cleared_by_recovery(repo, av):
    commit(repo, av, "a", b"a")
    av("rm", "a")
    before = (repo / ".av" / "index").read_bytes()
    av("commit", "-m", "removed")
    (repo / ".av" / "index").write_bytes(before)
    journal.recover(repo)
    assert Index(repo).removed == []


def test_replaying_twice_changes_nothing(repo, av):
    commit(repo, av, "a", b"a")
    snapshot = {p: p.read_bytes() for p in (repo / ".av").rglob("*") if p.is_file() and p.name != "lock"}
    assert journal.recover(repo) == 1
    assert {p: p.read_bytes() for p in (repo / ".av").rglob("*") if p.is_file() and p.name != "lock"} == snapshot


@pytest.mark.parametrize("tail", [b"\x01\x02", b"\xff\x00\x00\x00" + b"0" * 32 + b"short", None])
def test_a_torn_record_is_ignored(repo, av, tail):
    commit(repo, av, "a", b"a")
    path = repo / ".av" / "journal"
    good = path.read_bytes()
    path.write_bytes(good + tail if tail else good[:-1] + b"X")
    assert len(journal.read(repo)) == (1 if tail else 0)


def test_other_writes_checkpoint_first_so_a_reset_is_not_undone(repo, av):
    first = commit(repo, av, "a", b"a")
    commit(repo, av, "b", b"b")
    assert journal.pending(repo)
    av("reset", first)
    assert not journal.pending(repo) and tip(repo) == first
    av("status")
    assert tip(repo) == first


def test_add_leaves_the_journal_and_a_branch_change_empties_it(repo, av):
    commit(repo, av, "a", b"a")
    (repo / "c").write_text("c")
    av("add", "c")
    av("log")
    assert journal.pending(repo) and list(Index(repo).get_staged_entries()) == ["c"]
    av("branch", "x")
    av("checkout", "x", "--force")
    assert not journal.pending(repo)


def test_a_queued_commit_from_before_a_checkpoint_survives_a_lost_queue_file(repo, av):
    av("remote", "add", "origin", "http://registry.invalid")
    first = commit(repo, av, "a", b"a")
    journal.checkpoint(repo)
    second = commit(repo, av, "b", b"b")
    lose(repo, "pending_push")
    journal.recover(repo)
    assert [e["commit_hash"] for e in core.load_pending_push(repo)] == [first, second]


def test_delivering_a_commit_empties_the_journal_so_it_is_not_queued_again(repo, av):
    av("remote", "add", "origin", "http://registry.invalid")
    head = commit(repo, av, "a", b"a")
    core.remove_pending_push(repo, {head})
    assert not journal.pending(repo)
    journal.recover(repo)
    assert core.load_pending_push(repo) == []


def test_removing_everything_after_a_commit_is_not_undone(repo, av):
    commit(repo, av, "a", b"a")
    av("rm", "a")
    journal.recover(repo)
    assert Index(repo).entries == {} and Index(repo).removed == ["a"]


def test_the_journal_is_bounded(repo, av, monkeypatch):
    commit(repo, av, "f", b"0")
    record = journal.read(repo)[0]
    with core.RepoLock(repo):
        journal.append(repo, record)
    monkeypatch.setattr(journal, "MAX_RECORDS", 2)
    core._finalize_commit(
        repo, core.load_config(repo), _Offline(),
        commit_data={"parents": [tip(repo)], "message": "two", "tree": {}, "timestamp": "2026-01-01T00:00:00+00:00"},
        tree={}, ref_path=repo / ".av" / "refs" / "heads" / "main", head_path=repo / ".av" / "HEAD", idx=Index(repo))
    assert len(journal.read(repo)) == 1


class _Offline:
    locked = False

    def server_available(self):
        return False


def test_nothing_to_do_without_a_journal(repo):
    assert journal.recover(repo) == 0 and journal.read(repo) == []
    journal.checkpoint(repo)
    journal._sync(repo / ".av" / "absent")


def test_the_sdk_recovers_on_open(repo, av, lite):
    import av_sdk

    commit_hash = commit(repo, av, "a", b"a")
    lose(repo, f"commits/{commit_hash}.json")
    assert av_sdk.Repo(repo).log()[0]["hash"] == commit_hash


def test_recovery_leaves_a_damaged_index_alone_but_rebuilds_a_zeroed_one(repo, av):
    commit(repo, av, "a", b"a")
    (repo / ".av" / "index").write_bytes(b"{broken")
    journal.recover(repo)
    assert (repo / ".av" / "index").read_bytes() == b"{broken"
    (repo / ".av" / "index").write_bytes(b"\0" * 64)
    journal.recover(repo)
    assert list(Index(repo).entries) == ["a"]

"""`av merge --resolve / --continue / --abort`: conflicts settled file by file without losing either side."""
from __future__ import annotations

import json

import pytest


def commit(av, message):
    av("add", ".")
    return av.json("commit", "-m", message)["data"]["hash"]


@pytest.fixture
def conflict(repo, av):
    """main and exp both change train.py and model.bin differently; exp also adds a file and deletes another."""
    (repo / "train.py").write_text("base\n")
    (repo / "model.bin").write_bytes(b"base" * 1000)
    (repo / "old.txt").write_text("old")
    commit(av, "base")
    av("branch", "exp")
    av("checkout", "exp")
    (repo / "train.py").write_text("theirs\n")
    (repo / "model.bin").write_bytes(b"THEIRS" * 1000)
    (repo / "added.txt").write_text("added")
    (repo / "old.txt").write_text("changed by exp")
    theirs = commit(av, "exp work")
    av("checkout", "main")
    (repo / "train.py").write_text("ours\n")
    (repo / "model.bin").write_bytes(b"OURS" * 1000)
    av("rm", "old.txt")
    ours = commit(av, "main work")
    error = av.json("merge", "exp", code=14)["error"]
    assert error["data"]["conflicts"] == ["model.bin", "old.txt", "train.py"]
    assert (error["data"]["ours"], error["data"]["theirs"]) == (ours, theirs)
    return repo, ours, theirs


def test_resolve_file_by_file_then_continue(conflict, av):
    repo, ours, theirs = conflict
    assert av.json("merge", "--continue", code=15)["error"]["message"].startswith("Still conflicting")
    step = av.json("merge", "--resolve", "train.py", "--theirs")["data"]
    assert step["remaining"] == ["model.bin", "old.txt"] and (repo / "train.py").read_text() == "theirs\n"
    assert "Still conflicting: old.txt" in av("merge", "--resolve", str(repo / "model.bin"), "--ours").output
    assert "av merge --continue" in av("merge", "--resolve", "old.txt", "--ours").output
    assert not (repo / "old.txt").exists()
    done = av.json("merge", "--continue")["data"]
    assert done["parents"] == [ours, theirs] and done["conflicts_resolved"] == 3
    assert (repo / "added.txt").read_text() == "added" and (repo / "model.bin").read_bytes() == b"OURS" * 1000
    assert not (repo / ".av" / "merge_state.json").exists() and av.json("status")["data"]["modified"] == []
    # Nothing is lost: both sides of every conflicting file are still restorable byte for byte.
    for source, expected in ((ours, b"OURS"), (theirs, b"THEIRS")):
        av("restore", "--source", source, "model.bin")
        assert (repo / "model.bin").read_bytes() == expected * 1000


def test_text_output_of_continue_and_abort(conflict, av):
    repo, ours, _ = conflict
    for path in ("train.py", "model.bin", "old.txt"):
        av("merge", "--resolve", path, "--theirs")
    assert "Merged exp into main" in av("merge", "--continue", "-m", "settled").output
    assert av.json("log")["data"]["commits"][0]["message"] == "settled"


def test_abort_restores_this_branch(conflict, av):
    repo, ours, _ = conflict
    av("merge", "--resolve", "train.py", "--theirs")
    av("merge", "--resolve", "old.txt", "--theirs")
    result = av.json("merge", "--abort")["data"]
    assert result["restored"] == ["old.txt", "train.py"]
    assert (repo / "train.py").read_text() == "ours\n" and not (repo / "old.txt").exists()
    assert av.json("merge", "--abort", code=15)["error"]["message"] == "No merge to abort."
    assert "Merge aborted" not in av("status").output


def test_abort_before_resolving_and_with_broken_state(conflict, av):
    repo, _, _ = conflict
    assert "0 file(s) restored" in av("merge", "--abort").output
    av.json("merge", "exp", code=14)
    (repo / ".av" / "merge_state.json").write_text("not json")
    assert "cannot be read" in av.json("merge", "--continue", code=15)["error"]["message"]
    assert av.json("merge", "--abort")["data"]["restored"] == []


def test_guards(conflict, av):
    repo, _, _ = conflict
    for args in (("--resolve", "train.py"), ("--resolve", "train.py", "--ours", "--theirs"),
                 ("--continue", "--abort"), ("exp", "--continue")):
        assert av.json("merge", *args, code=15)["error"]["code"] == "validation"
    assert "not one of the conflicting" in av.json("merge", "--resolve", "added.txt", "--ours", code=15)["error"]["message"]
    (repo / "added.txt").write_text("untracked, and the other side adds it")
    assert "added.txt" in av.json("merge", "--resolve", "train.py", "--ours", "--force", code=15)["error"]["message"]
    (repo / "added.txt").unlink()
    (repo / "train.py").write_text("edited by hand\n")
    av("merge", "--resolve", "train.py", "--ours", "--force")
    assert av.json("merge", code=15)["error"]["message"] == "Name the branch or commit to merge."


def test_other_changes_must_be_committed_first(repo, av, conflict):
    repo, _, _ = conflict
    (repo / "extra.txt").write_text("x")
    av("add", "extra.txt")
    assert "other changes" in av.json("merge", "--resolve", "train.py", "--ours", code=15)["error"]["message"]
    av("unstage", "extra.txt")
    for path in ("train.py", "model.bin", "old.txt"):
        av("merge", "--resolve", path, "--ours")
    av("add", "extra.txt")
    assert "other changes" in av.json("merge", "--continue", code=15)["error"]["message"]


def test_a_moved_branch_invalidates_the_merge(conflict, av):
    repo, _, theirs = conflict
    av("merge", "--resolve", "train.py", "--ours")
    av("checkout", "exp", "--force")
    assert "no longer the current branch tip" in av.json("merge", "--continue", code=15)["error"]["message"]
    av("checkout", theirs, "--force")
    assert "detached" in av.json("merge", "--continue", code=15)["error"]["message"]


def test_without_a_conflict(repo, av):
    (repo / "a").write_text("a")
    commit(av, "one")
    assert "No conflicting merge" in av.json("merge", "--continue", code=15)["error"]["message"]


def test_conflicting_merge_still_offers_the_policy_flags(conflict, av):
    repo, _, _ = conflict
    out = av("merge", "exp", code=14).output
    assert "--resolve PATH" in out
    report = json.loads((repo / ".av" / "last_conflict.json").read_text())
    assert report["remediation"][0].startswith("av merge --resolve")
    assert av.json("merge", "exp", "--theirs")["data"]["resolution"] == "theirs"

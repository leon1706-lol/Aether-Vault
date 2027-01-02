"""The everyday commands a Git user reaches for, and the safety rules they keep."""
from __future__ import annotations

import os
import stat

import pytest

from python.av_engine.markers import LIMIT, as_text, has_markers, merge_text


def commit(av, message, *extra):
    av("add", ".")
    return av.json("commit", "-m", message, *extra)["data"]["hash"]


@pytest.fixture
def base(repo, av):
    (repo / "train.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    (repo / "notes.txt").write_text("notes\n")
    (repo / "old.txt").write_text("old\n")
    commit(av, "base")
    return repo


def test_commit_all_stages_changes_and_deletions_but_not_new_files(base, av):
    (base / "train.py").write_text("changed\n")
    (base / "old.txt").unlink()
    (base / "new.txt").write_text("new\n")
    av("commit", "-a", "-m", "all")
    status = av.json("status")["data"]
    assert status["modified"] == status["deleted"] == status["staged"] == [] and status["untracked"] == ["new.txt"]
    av("restore", "--source", "HEAD~1", "old.txt")
    assert (base / "old.txt").read_text() == "old\n"


def test_switch_and_checkout_b(base, av):
    (base / "notes.txt").write_text("edited\n")
    assert "new branch 'exp'" in av("switch", "-c", "exp").output  # the edit comes along
    assert av.json("status")["data"]["branch"] == "exp"
    assert (base / "notes.txt").read_text() == "edited\n"
    commit(av, "on exp")
    assert "Switched to 'main'" in av("switch", "main").output
    assert av.json("checkout", "-b", "from-exp", "exp")["data"]["created"] is True
    assert (base / "notes.txt").read_text() == "edited\n"
    assert av.json("switch", "-c", "third", "main")["data"]["branch"] == "third"
    assert (base / "notes.txt").read_text() == "notes\n"
    assert "No branch 'HEAD'" in av("switch", "HEAD", code=15).output
    assert av.json("switch", "exp")["data"]["branch"] == "exp"
    av("switch", code=2), av("checkout", code=2)


def test_a_refused_switch_leaves_no_branch_behind(base, av):
    av("switch", "-c", "exp")
    (base / "notes.txt").write_text("on exp\n")
    commit(av, "on exp")
    (base / "notes.txt").write_text("unsaved\n")
    assert "overwritten by switch" in av("switch", "-c", "again", "main", code=15).output
    assert "again" not in [b["name"] for b in av.json("branch")["data"]["branches"]]
    assert "not found" in av("switch", "-c", "x", "no-such", code=15).output
    av("switch", "-c", "exp", code=15)  # exists
    (base / "notes.txt").write_text("on exp\n")


def test_no_new_branch_in_the_middle_of_a_merge(base, av):
    av("switch", "-c", "exp")
    (base / "notes.txt").write_text("theirs\n")
    commit(av, "exp")
    av("switch", "main")
    (base / "notes.txt").write_text("ours\n")
    commit(av, "main")
    av("merge", "exp", code=14)
    assert "merge is in progress" in av("switch", "-c", "other", code=15).output
    assert "other" not in [b["name"] for b in av.json("branch")["data"]["branches"]]


def test_restore_without_source_means_head(base, av):
    (base / "notes.txt").write_text("edited\n")
    av("restore", "notes.txt", code=15)
    av("restore", "--force", "notes.txt")
    assert (base / "notes.txt").read_text() == "notes\n"


def test_stash_keeps_deletions_and_optionally_untracked_files(base, av):
    (base / "old.txt").unlink()  # deleted, not staged
    av("rm", "notes.txt")  # staged deletion
    (base / "scratch.txt").write_text("scratch\n")
    out = av("stash", "-u").output
    assert "Staged [" not in out
    assert (base / "old.txt").read_text() == "old\n" and (base / "notes.txt").read_text() == "notes\n"
    assert not (base / "scratch.txt").exists()
    assert av.json("status")["data"]["removed"] == []
    av("stash", "pop")
    status = av.json("status")["data"]
    assert status["deleted"] == ["old.txt"] and status["removed"] == ["notes.txt"]
    assert status["untracked"] == ["scratch.txt"] and (base / "scratch.txt").read_text() == "scratch\n"


def test_stash_without_u_leaves_untracked_files(base, av):
    (base / "scratch.txt").write_text("scratch\n")
    assert av.json("stash")["data"]["reason"] == "nothing_to_stash"
    assert av.json("stash", "push", "--include-untracked")["data"]["file_count"] == 1


def test_stash_of_an_untracked_removal_and_refusals(base, av):
    av("rm", "--cached", "notes.txt")
    av("rm", "--cached", "old.txt")
    (base / "old.txt").write_text("edited after rm\n")
    av("stash")
    assert (base / "old.txt").read_text() == "old\n"
    (base / "old.txt").write_text("in the way\n")
    assert "would be lost" in av("stash", "pop", code=15).output
    av("restore", "--force", "old.txt")
    av("stash", "pop")
    assert (base / "notes.txt").read_text() == "notes\n" and (base / "old.txt").read_text() == "edited after rm\n"
    assert av.json("status")["data"]["removed"] == ["notes.txt", "old.txt"]


def test_rm_cached_does_not_drop_a_version_that_only_add_holds(base, av):
    (base / "notes.txt").write_text("added\n")
    av("add", "notes.txt")
    (base / "notes.txt").write_text("edited again\n")
    assert "Nothing was removed" in av("rm", "--cached", "notes.txt", code=15).output
    (base / "notes.txt").write_text("added\n")
    av("rm", "--cached", "notes.txt")  # the file still holds the added version
    assert (base / "notes.txt").is_file()


def test_merge_leaves_unrelated_edits_alone(base, av):
    av("switch", "-c", "exp")
    (base / "train.py").write_text("theirs\n")
    commit(av, "exp")
    av("switch", "main")
    (base / "notes.txt").write_text("unsaved\n")
    (base / "old.txt").unlink()
    assert av.json("merge", "exp")["data"]["fast_forward"] is True
    assert (base / "train.py").read_text() == "theirs\n"
    status = av.json("status")["data"]
    assert status["modified"] == ["notes.txt"] and status["deleted"] == ["old.txt"]
    assert (base / "notes.txt").read_text() == "unsaved\n"


def test_a_true_merge_commits_without_the_unrelated_edit(base, av):
    av("switch", "-c", "exp")
    (base / "train.py").write_text("theirs\n")
    commit(av, "exp")
    av("switch", "main")
    (base / "old.txt").write_text("ours\n")
    commit(av, "main")
    (base / "notes.txt").write_text("unsaved\n")
    av("merge", "exp")
    assert av.json("status")["data"]["modified"] == ["notes.txt"]
    av("restore", "--force", "notes.txt")
    assert (base / "notes.txt").read_text() == "notes\n" and (base / "train.py").read_text() == "theirs\n"


def test_merge_still_refuses_staged_changes_and_edits_to_merged_files(base, av):
    av("switch", "-c", "exp")
    (base / "train.py").write_text("theirs\n")
    commit(av, "exp")
    av("switch", "main")
    (base / "notes.txt").write_text("staged\n")
    av("add", "notes.txt")
    av("merge", "exp", code=15)
    av("unstage", "notes.txt")
    av("restore", "--force", "notes.txt")
    (base / "train.py").write_text("unsaved\n")
    assert av.json("merge", "exp", code=15)["error"]["data"]["dirty"] == ["train.py"]


@pytest.fixture
def clash(base, av):
    av("switch", "-c", "exp")
    (base / "train.py").write_text("one\nTHEIRS\nthree\nfour\nfive\nsix\n")
    (base / "model.bin").write_bytes(b"\0theirs")
    commit(av, "exp")
    av("switch", "main")
    (base / "train.py").write_text("one\nOURS\nthree\nfour\nfive\n")
    (base / "model.bin").write_bytes(b"\0ours")
    commit(av, "main")
    return base


def test_markers_at_merge_time(clash, av):
    error = av.json("merge", "exp", "--markers", code=14)["error"]
    assert error["data"]["markers"] == {"marked": ["train.py"], "not_marked": ["model.bin"]}
    text = (clash / "train.py").read_text()
    assert text == ("one\n<<<<<<< ours (main)\nOURS\n=======\nTHEIRS\n>>>>>>> theirs (exp)\n"
                    "three\nfour\nfive\nsix\n")  # the line only exp added merges cleanly
    av("add", "train.py")
    av("merge", "--resolve", "model.bin", "--theirs")
    assert "markers are still in the file" in av("merge", "--continue", code=15).output
    (clash / "train.py").write_text("one\nBOTH\nthree\n")
    av("add", "train.py")
    av("merge", "--continue")
    assert (clash / "train.py").read_text() == "one\nBOTH\nthree\n"


def test_markers_after_a_conflict_can_be_aborted_or_replaced(clash, av):
    out = av("merge", "exp", code=14).output
    assert "--markers" in out
    assert "marked     train.py" in av("merge", "--markers").output
    av("merge", "--resolve", "train.py", "--theirs")  # unedited markers hold nothing of the user's
    assert "THEIRS" in (clash / "train.py").read_text()
    av("merge", "--abort")
    av("merge", "exp", "--markers", code=14)
    av("merge", "--abort")
    assert (clash / "train.py").read_text() == "one\nOURS\nthree\nfour\nfive\n"
    assert av.json("status")["data"]["modified"] == []


def test_edited_markers_are_not_overwritten(clash, av):
    av("merge", "exp", "--markers", code=14)
    (clash / "train.py").write_text("half done\n")
    assert "would be lost" in av("merge", "--abort", code=15).output
    assert av.json("merge", "--markers", code=15)["error"]["code"] == "validation"
    assert av.json("merge", "--markers", "--force")["data"]["marked"] == ["train.py"]
    av("merge", "--markers", "--continue", code=15)


def test_three_way_line_merge():
    base = "a\nb\nc\nd\ne\n"
    assert merge_text(base, "A\nb\nc\nd\ne\n", "a\nb\nc\nd\nE\n", "o", "t") == "A\nb\nc\nd\nE\n"
    assert merge_text(base, "a\nX\nc\nd\ne\n", "a\nX\nc\nd\ne\n", "o", "t") == "a\nX\nc\nd\ne\n"
    assert merge_text("", "left", "right", "o", "t") == "<<<<<<< o\nleft\n=======\nright\n>>>>>>> t\n"
    assert "=======\n>>>>>>> t" in merge_text(base, "a\nB\nc\nd\ne\n", "a\nc\nd\ne\n", "o", "t")
    assert as_text(b"\0") is None and as_text(b"\xff") is None and as_text(b"x" * (LIMIT + 1)) is None
    assert has_markers("<<<<<<< a\n>>>>>>> b\n") and not has_markers("======\n")


def test_push_takes_the_registry_name(base, av):
    assert "add origin" in av("push", "origin", code=15).output
    assert "once" in av("push", "origin", "--remote", "cloud", code=15).output


def test_author_setting(base, av, monkeypatch):
    monkeypatch.delenv("AV_AUTHOR", raising=False)
    av("config", "--author", "Ada")
    assert av.json("config")["data"]["author"] == "Ada" and "Ada" in av("config").output
    (base / "notes.txt").write_text("by ada\n")
    commit(av, "signed")
    assert av.json("log")["data"]["commits"][0]["author"] == "Ada"
    monkeypatch.setenv("AV_AUTHOR", "Grace")
    (base / "notes.txt").write_text("by grace\n")
    commit(av, "other")
    assert av.json("log")["data"]["commits"][0]["author"] == "Grace"
    assert "anonymous" in av("config", "--author", "").output


def test_local_gc_says_what_it_kept(base, av):
    assert av.json("gc", "--local", "--dry-run")["data"]["kept_referenced"] >= 3
    assert "still name" in av("gc", "--local", "--dry-run").output


@pytest.mark.skipif(os.name == "nt", reason="Windows relies on the folder's ACL")
def test_the_config_file_is_private(base, av):
    config = base / ".av" / "config"
    av("config", "--author", "Ada")
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    config.chmod(0o644)  # as an older av left it
    os.utime(config, ns=(1, 1))
    av("status")
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_markers_skip_what_cannot_be_merged_by_lines(base, av):
    av("switch", "-c", "exp")
    (base / "big.txt").write_text("theirs\n" * (LIMIT // 6))
    (base / "model.bin").write_bytes(b"\0theirs")
    (base / "train.py").write_text("theirs\n")
    (base / "old.txt").write_text("kept by exp\n")
    commit(av, "exp")
    av("switch", "main")
    av("rm", "old.txt")  # deleted here, changed there: no two texts to combine
    (base / "big.txt").write_text("ours\n" * (LIMIT // 4))
    (base / "model.bin").write_bytes(b"\0ours")
    (base / "train.py").write_text("ours\n")
    commit(av, "main")
    av("merge", "exp", code=14)
    av("merge", "--resolve", "train.py", "--ours")  # decided already, so it gets no markers
    assert av.json("merge", "--markers")["data"] == {"marked": [], "not_marked": ["big.txt", "model.bin", "old.txt"]}


def test_a_resolution_whose_object_is_gone_is_reported_not_crashed(base, av, monkeypatch):
    from av_core import codec as objcodec

    from python.av_engine import mergeflow

    monkeypatch.setattr(objcodec, "iter_object", lambda path: (_ for _ in ()).throw(OSError("gone")))
    assert mergeflow._marked(base, "0" * 64) is False


def test_stash_after_add_then_delete(base, av):
    (base / "new.txt").write_text("new\n")
    av("add", "new.txt")
    (base / "new.txt").unlink()
    (base / "train.py").write_text("changed\n")
    av("stash")
    av("stash", "pop")
    assert (base / "train.py").read_text() == "changed\n"


def test_stash_of_a_file_that_was_only_added_then_removed(base, av):
    (base / "new.txt").write_text("new\n")
    av("add", "new.txt")
    av("rm", "--force", "new.txt")  # leaves a removal of a path HEAD never had
    (base / "train.py").write_text("changed\n")
    av("stash")
    av("stash", "pop")
    assert (base / "train.py").read_text() == "changed\n" and not (base / "new.txt").exists()


def test_a_branch_cannot_start_at_a_commit_this_repository_does_not_hold(base, av):
    missing = "ab" * 32
    (base / ".av" / "refs" / "heads" / "ghost").write_text(missing)
    assert "not found" in av("switch", "-c", "x", "ghost", code=15).output

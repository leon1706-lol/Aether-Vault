"""What a first-time user must not lose or be left guessing about."""
from __future__ import annotations

import os

import pytest

from python.av_sdk import Repo

from .conftest import lite_process
from _engine_patch import patch_engine  # noqa: E402


def commit(av, path, content, message):
    path.write_text(content, encoding="utf-8")
    av("add", path.name)
    av("commit", "-m", message)


def test_restore_never_overwrites_what_no_commit_holds(repo, av):
    model = repo / "model.txt"
    commit(av, model, "one", "first")
    av("tag", "create", "best")
    commit(av, model, "two two", "second")
    model.write_text("not committed", encoding="utf-8")
    error = av.json("restore", "--source", "best", "model.txt", code=15)["error"]
    assert "--force" in error["message"] and error["data"]["dirty_paths"] == ["model.txt"]
    assert model.read_text(encoding="utf-8") == "not committed"
    av("add", "model.txt")  # staged is still in no commit
    av("restore", "--source", "best", "model.txt", code=15)
    av("restore", "--source", "best", "--force", "model.txt")
    assert model.read_text(encoding="utf-8") == "one"
    av("restore", "--source", "HEAD", "model.txt")  # "one" is in the first commit: nothing is lost
    av("restore", "--source", "best", "model.txt")
    model.unlink()
    av("restore", "--source", "HEAD", "model.txt")


def test_sdk_restore_takes_force(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("changed here", encoding="utf-8")
    sdk = Repo(repo)
    with pytest.raises(Exception, match="--force"):
        sdk.restore("HEAD", "note.txt")
    sdk.restore("HEAD", "note.txt", force=True)
    assert note.read_text(encoding="utf-8") == "one"


@pytest.mark.parametrize("target", [".", "../other", "some/folder", "a\\b"])
def test_clone_refuses_a_folder(tmp_path, av, lite, target, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert "not a folder" in av.json("clone", target, code=15)["error"]["message"]


def test_lite_clone_needs_a_registry(tmp_path):
    result = lite_process(tmp_path, "clone", "project", env={"AV_REMOTE_URL": ""})
    assert result.returncode == 15 and "--remote-url" in result.stderr + result.stdout


def test_messages_say_what_to_do(repo, av):
    note = repo / "note.txt"
    commit(av, note, "a" * 100, "first")
    assert "staged:   note.txt" not in av("status").output
    note.write_text("a" * 101, encoding="utf-8")
    av("add", "note.txt")
    assert "staged:   note.txt" in av("status").output
    staged = av("diff", "--staged").output
    assert "staged changes" in staged and "stored whole" in staged
    av("commit", "-m", "second", "--metric", "val_loss=0.25")
    assert "val_loss=0.25" in av("log").output and " UTC" in av("log").output
    assert "Uncommitted changes are not included" in av("diff").output
    assert "changed  note.txt" in av("show", "HEAD").output
    assert "gc --local --dry-run" in av("gc", code=27).output
    victim = next(p for p in (repo / ".av" / "objects").rglob("*") if p.is_file())
    victim.write_bytes(b"damaged")
    assert "To repair" in av("fsck", code=26).output


@pytest.mark.parametrize("how", ["pop", "apply"])
def test_a_stash_never_overwrites_what_no_commit_holds(repo, av, how):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("shelved work", encoding="utf-8")
    av("stash")
    note.write_text("newer work", encoding="utf-8")
    error = av.json("stash", how, code=15)["error"]
    assert "the stash is kept" in error["message"] and note.read_text(encoding="utf-8") == "newer work"
    av("stash", how, "--force")
    assert note.read_text(encoding="utf-8") == "shelved work"


def test_stash_keeps_an_edit_made_after_add(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("staged text", encoding="utf-8")
    av("add", "note.txt")
    note.write_text("typed after the add", encoding="utf-8")
    status = av.json("status")["data"]
    assert status["staged"] == ["note.txt"] and status["modified"] == ["note.txt"]
    av("stash")
    assert note.read_text(encoding="utf-8") == "one"
    av("stash", "pop")
    assert note.read_text(encoding="utf-8") == "typed after the add"


def test_rm_keeps_a_file_whose_text_is_in_no_commit(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("not committed", encoding="utf-8")
    error = av.json("rm", "note.txt", code=15)["error"]
    assert "--force" in error["message"] and error["data"]["dirty_paths"] == ["note.txt"]
    with pytest.raises(Exception, match="--cached"):
        Repo(repo).rm("note.txt")
    assert note.read_text(encoding="utf-8") == "not committed"
    av("rm", "--force", "note.txt")
    assert not note.exists()


def test_merge_never_overwrites_an_untracked_file(repo, av):
    commit(av, repo / "base.txt", "base", "first")
    av("branch", "side")
    av("checkout", "side")
    commit(av, repo / "new.txt", "from side", "side adds new.txt")
    av("checkout", "main")
    (repo / "new.txt").write_text("my own untracked text", encoding="utf-8")
    assert av.json("merge", "side", code=15)["error"]["data"]["dirty"] == ["new.txt"]
    commit(av, repo / "base.txt", "base again", "main moves on")  # now a merge commit, not a fast-forward
    assert av.json("merge", "side", code=15)["error"]["data"]["dirty"] == ["new.txt"]
    assert (repo / "new.txt").read_text(encoding="utf-8") == "my own untracked text"


def test_merge_continue_never_overwrites_an_untracked_file(repo, av):
    commit(av, repo / "keep.txt", "base", "first")
    av("branch", "side")
    av("checkout", "side")
    commit(av, repo / "keep.txt", "theirs text", "side edits")
    commit(av, repo / "new.txt", "from side", "side adds new.txt")
    av("checkout", "main")
    commit(av, repo / "keep.txt", "our text here", "main edits")
    av("merge", "side", code=14)
    (repo / "new.txt").write_text("written during the conflict", encoding="utf-8")
    av("merge", "--resolve", "keep.txt", "--ours", code=15)
    assert (repo / "new.txt").read_text(encoding="utf-8") == "written during the conflict"


def conflict(repo, av):
    note = repo / "keep.txt"
    commit(av, note, "base", "first")
    av("branch", "side")
    av("checkout", "side")
    commit(av, note, "their longer text", "side edits")
    av("checkout", "main")
    commit(av, note, "our text", "main edits")
    av("merge", "side", code=14)
    return note


@pytest.mark.parametrize("side", ["--ours", "--theirs"])
def test_resolve_keeps_a_hand_edit(repo, av, side):
    note = conflict(repo, av)
    note.write_text("edited by hand, both ideas", encoding="utf-8")
    assert "--force" in av.json("merge", "--resolve", "keep.txt", side, code=15)["error"]["message"]
    assert note.read_text(encoding="utf-8") == "edited by hand, both ideas"
    av("merge", "--resolve", "keep.txt", side, "--force")


def test_adding_a_hand_edit_resolves_the_conflict(repo, av):
    note = conflict(repo, av)
    assert av.json("status")["data"]["merging"] == {"target": "side", "unresolved": ["keep.txt"]}
    assert "still conflicting: keep.txt" in av("status").output
    av("stash", code=15)
    av("stash", "pop", code=15)
    note.write_text("edited by hand, both ideas", encoding="utf-8")
    av("add", "keep.txt")
    assert "every conflict is resolved" in av("status").output
    av("merge", "--continue")
    assert note.read_text(encoding="utf-8") == "edited by hand, both ideas"
    assert "merging" not in av.json("status")["data"]


def test_continue_and_abort_keep_an_edit_made_after_resolving(repo, av):
    note = conflict(repo, av)
    av("merge", "--resolve", "keep.txt", "--theirs")
    note.write_text("changed my mind about this", encoding="utf-8")
    av("merge", "--continue", code=15)
    av("merge", "--abort", code=15)
    assert note.read_text(encoding="utf-8") == "changed my mind about this"
    av("add", "keep.txt")  # the hand edit now counts, over the earlier --theirs
    av("merge", "--continue")
    assert note.read_text(encoding="utf-8") == "changed my mind about this"


def test_choosing_a_side_after_add_and_a_staged_removal(repo, av):
    note = conflict(repo, av)
    note.write_text("edited by hand, both ideas", encoding="utf-8")
    av("add", "keep.txt")
    av("merge", "--resolve", "keep.txt", "--theirs", "--force")
    av("rm", "keep.txt", "--force")
    av("merge", "--resolve", "keep.txt", "--theirs")
    assert note.read_text(encoding="utf-8") == "their longer text"
    av("rm", "keep.txt", "--force")
    av("merge", "--continue")
    assert not note.exists() and "keep.txt" not in av("ls-files").output


def test_abort_force_drops_the_edit(repo, av):
    note = conflict(repo, av)
    av("merge", "--resolve", "keep.txt", "--theirs")
    note.write_text("throwaway edit here", encoding="utf-8")
    av("merge", "--abort", "--force")
    assert note.read_text(encoding="utf-8") == "our text"


def test_a_file_and_a_folder_trading_places_never_leave_half_a_switch(repo, av):
    commit(av, repo / "base.txt", "base", "first")
    av("branch", "side")
    av("checkout", "side")
    commit(av, repo / "thing", "a file", "side adds a file")
    (repo / "dir").mkdir()
    (repo / "dir" / "inner.txt").write_text("in a folder", encoding="utf-8")
    av("add", "dir")
    av("commit", "-m", "side adds a folder")
    av("checkout", "main")
    (repo / "thing").mkdir()
    (repo / "thing" / "mine.txt").write_text("mine", encoding="utf-8")  # untracked folder where a file must go
    (repo / "dir").write_text("my file", encoding="utf-8")  # untracked file where a folder must go
    for command in (("checkout", "side"), ("merge", "side"), ("reset", "side", "--hard", "--yes")):
        result = av(*command, code=15)
        assert "out of the way" in result.output and "Traceback" not in result.output
        assert (repo / "thing" / "mine.txt").read_text(encoding="utf-8") == "mine"
        assert (repo / "dir").read_text(encoding="utf-8") == "my file"
        assert av.json("status")["data"]["branch"] == "main"


def test_tracked_files_and_folders_can_trade_places(repo, av):
    commit(av, repo / "thing", "a file", "first")
    av("branch", "side")
    av("checkout", "side")
    av("rm", "thing")
    (repo / "thing").mkdir()
    (repo / "thing" / "inner.txt").write_text("now a folder", encoding="utf-8")
    av("add", "thing")
    av("commit", "-m", "folder instead")
    av("checkout", "main")
    assert (repo / "thing").read_text(encoding="utf-8") == "a file"
    av("checkout", "side")
    assert (repo / "thing" / "inner.txt").read_text(encoding="utf-8") == "now a folder"


def test_a_staged_version_survives_stash_and_rm(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("only ever added", encoding="utf-8")
    av("add", "note.txt")
    note.write_text("one", encoding="utf-8")  # back to the committed text
    assert av.json("rm", "note.txt", code=15)["error"]["data"]["dirty_paths"] == ["note.txt"]
    av("stash")
    av("stash", "pop")
    assert note.read_text(encoding="utf-8") == "one"
    av("commit", "-m", "the added version")
    note.write_text("changed", encoding="utf-8")
    av("restore", "--source", "HEAD", "note.txt", "--force")
    assert note.read_text(encoding="utf-8") == "only ever added"


def test_no_commit_or_checkout_in_the_middle_of_a_merge(repo, av):
    note = conflict(repo, av)
    (repo / "other.txt").write_text("unrelated", encoding="utf-8")
    av("add", "other.txt")
    assert "merge is in progress" in av("commit", "-m", "x", code=15).output
    assert "merge is in progress" in av("checkout", "side", code=15).output
    with pytest.raises(Exception, match="merge is in progress"):
        Repo(repo).commit("x")
    av("reset", "HEAD", "--hard", "--yes")
    assert "merging" not in av.json("status")["data"] and note.read_text(encoding="utf-8") == "our text"


def test_abort_leaves_a_clean_status(repo, av):
    conflict(repo, av)
    av("merge", "--resolve", "keep.txt", "--theirs")
    av("merge", "--abort")
    assert av.json("status")["data"]["modified"] == []


def test_stash_pop_does_not_replace_a_newer_commit(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    note.write_text("stashed edit", encoding="utf-8")
    av("stash")
    commit(av, note, "newer committed text", "second")
    assert av.json("stash", "pop", code=15)["error"]["data"]["dirty_paths"] == ["note.txt"]
    assert note.read_text(encoding="utf-8") == "newer committed text"
    av("stash", "pop", "--force")
    assert note.read_text(encoding="utf-8") == "stashed edit"


def test_a_touched_or_copied_file_is_not_modified(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    os.utime(note, (1, 1))
    assert av.json("status")["data"]["modified"] == []
    assert av.json("status")["data"]["modified"] == []  # the remembered hash answers the second time
    av("branch", "side")
    av("checkout", "side")  # not a refusal
    (repo / ".av" / "touched.json").write_text("not json")
    os.utime(note, (2, 2))
    assert av.json("status")["data"]["modified"] == []
    note.write_text("two", encoding="utf-8")  # same size, other bytes
    assert av.json("status")["data"]["modified"] == ["note.txt"]


def test_a_cache_that_cannot_be_written_is_not_an_error(repo, av, monkeypatch):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    os.utime(note, (1, 1))
    patch_engine(monkeypatch, "atomic_write_json", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    assert av.json("status")["data"]["modified"] == []


def test_diff_working_shows_what_was_not_added(repo, av):
    note = repo / "note.txt"
    commit(av, note, "one", "first")
    commit(av, repo / "gone.txt", "bye", "second")
    note.write_text("edited, not added", encoding="utf-8")
    (repo / "gone.txt").unlink()
    data = av.json("diff", "--working")["data"]
    assert [e["path"] for e in data["files"]["changed"]] == ["note.txt"] and data["target"] is None
    assert [e["path"] for e in data["files"]["removed"]] == ["gone.txt"]
    assert "as they are now" in av("diff", "--working").output
    assert av.json("status")["data"]["staged"] == []  # the index was not touched
    av("diff", "--working", "--staged", code=15)

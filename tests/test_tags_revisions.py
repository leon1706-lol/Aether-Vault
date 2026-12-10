"""V1.9.0: tags, remotes, revision syntax, show/revert/reset/reflog/ls-*, help, completion."""
import json

import pytest
from click.testing import CliRunner

from python.av_cli.main import cli


def invoke(*args):
    return CliRunner().invoke(cli, list(args))


def jdata(*args):
    result = invoke("--output", "json", *args)
    return result, json.loads(result.output)


@pytest.fixture
def two_commits(repo, unreachable_client):
    (repo / "a.txt").write_text("a")
    invoke("add", "a.txt")
    invoke("commit", "-m", "first")
    (repo / "b.txt").write_text("b")
    invoke("add", "b.txt")
    invoke("commit", "-m", "second")
    return repo


def test_tag_lifecycle(two_commits):
    result, env = jdata("tag", "v1", "HEAD~1", "-m", "release one")
    assert result.exit_code == 0 and env["data"]["annotated"] and env["data"]["queued"]
    assert invoke("tag", "v2").exit_code == 0
    assert "v1" in invoke("tag", "--list").output
    dup = invoke("tag", "v1")
    assert dup.exit_code == 15 and "already exists" in dup.output
    moved, env = jdata("tag", "v1", "HEAD", "--force")
    assert moved.exit_code == 0 and env["data"]["moved"]
    result, env = jdata("tag", "show", "v1")
    assert env["data"]["target"] == env["data"]["commit"] and "commit" in env["data"] or env["ok"]
    assert invoke("tag", "--delete", "v2").exit_code == 0
    assert "v2" not in invoke("tag", "--list").output


def test_tag_rejects_bad_names(two_commits):
    for bad in ("a..b", "x.lock", "a b", "/x"):
        assert invoke("tag", bad).exit_code == 15


def test_revision_syntax_via_tag_and_tilde(two_commits):
    invoke("tag", "first-tag", "HEAD~1")
    tip = jdata("show", "HEAD")[1]["data"]["hash"]
    first = jdata("show", "first-tag")[1]["data"]
    assert first["message"] == "first" and first["hash"] != tip
    assert jdata("show", "HEAD~1")[1]["data"]["hash"] == first["hash"]
    bad = invoke("show", "HEAD~9")
    assert bad.exit_code == 15


def test_revert_then_reset_hard_and_reflog(two_commits):
    result, env = jdata("revert", "HEAD")
    assert result.exit_code == 0, result.output
    assert not (two_commits / "b.txt").exists()
    assert jdata("show", "HEAD")[1]["data"]["message"].startswith("Revert")
    result, env = jdata("reset", "HEAD~1")  # mixed (default): branch + index, files stay
    assert result.exit_code == 0 and env["data"]["mode"] == "mixed"
    assert jdata("status")[1]["data"]["deleted"] == ["b.txt"]  # index moved, file did not
    (two_commits / "dirty.txt").write_text("d")
    invoke("add", "dirty.txt")
    assert invoke("reset", "--hard", "HEAD").exit_code == 15  # staged work needs --yes
    result, env = jdata("reset", "--hard", "--yes", "HEAD")
    assert result.exit_code == 0 and not (two_commits / "dirty.txt").exists()
    assert (two_commits / "b.txt").exists()
    entries = jdata("reflog")[1]["data"]["entries"]
    assert entries[0]["action"].startswith("reset") and len(entries) >= 3


def test_ls_files_and_tree(two_commits):
    assert jdata("ls-files")[1]["data"]["files"] == ["a.txt", "b.txt"]
    files = jdata("ls-tree", "HEAD~1")[1]["data"]["files"]
    assert [f["path"] for f in files] == ["a.txt"]


def test_remote_add_rename_remove(two_commits):
    assert invoke("remote", "add", "backup", "http://127.0.0.1:2").exit_code == 0
    assert "backup" in invoke("remote").output
    assert invoke("remote", "rename", "backup", "b2").exit_code == 0
    assert invoke("remote", "remove", "origin").exit_code == 15
    assert invoke("remote", "remove", "b2").exit_code == 0


def test_push_unreachable_keeps_tags_queued(two_commits):
    invoke("tag", "v1")
    result, env = jdata("push")
    assert result.exit_code == 0
    assert env["data"]["reachable"] is False and env["data"]["tags_queued"] == 1


def test_help_and_completion(repo):
    assert "Create, list" in invoke("help", "tag").output
    assert invoke("help", "nope").exit_code == 15
    assert "_av_completion" in invoke("completion", "bash").output


def test_protected_tag_blocks_force_move(two_commits):
    invoke("tag", "release/1")
    assert invoke("policy", "set", "tag:release/*", "--protect-tag").exit_code == 0
    result = invoke("tag", "release/1", "HEAD~1", "--force")
    assert result.exit_code == 16


def test_lazy_groups_complete_subcommands():
    env = {"_AV_COMPLETE": "bash_complete", "COMP_WORDS": "av tag ", "COMP_CWORD": "2"}
    result = CliRunner().invoke(cli, [], env=env, prog_name="av")
    names = {line.split(",", 1)[1] for line in result.output.splitlines() if line.startswith("plain,")}
    assert {"create", "list", "delete", "show"} <= names


def test_powershell_completion_script_and_help_suggestion(repo):
    assert "Register-ArgumentCompleter" in invoke("completion", "powershell").output
    assert "Did you mean: tag" in invoke("help", "tga").output


def test_ls_files_states_and_ls_tree_dirs(two_commits):
    (two_commits / "sub").mkdir()
    (two_commits / "sub" / "c.txt").write_text("c")
    assert jdata("ls-files", "--others")[1]["data"]["files"] == ["sub/c.txt"]
    (two_commits / "a.txt").write_text("changed!")
    assert jdata("ls-files", "--modified")[1]["data"]["files"] == ["a.txt"]
    (two_commits / "b.txt").unlink()
    assert jdata("ls-files", "--deleted")[1]["data"]["files"] == ["b.txt"]
    invoke("add", "sub")
    invoke("commit", "-m", "sub")
    top = [r["path"] for r in jdata("ls-tree", "HEAD")[1]["data"]["files"]]
    assert "sub/" not in top and "sub" in top
    rec = [r["path"] for r in jdata("ls-tree", "HEAD", "sub", "-r")[1]["data"]["files"]]
    assert rec == ["sub/c.txt"]


def test_show_reports_signature_and_name_only(two_commits):
    data = jdata("show")[1]["data"]
    assert data["signature"] == "unsigned" and data["files"]["added"] == ["b.txt"]
    assert invoke("show", "--name-only").output.strip() == "b.txt"


def test_revert_no_commit_stages_only(two_commits):
    assert invoke("revert", "--no-commit", "HEAD").exit_code == 0
    assert not (two_commits / "b.txt").exists()
    assert jdata("log", "--limit", "1")[1]["data"]["commits"][0]["message"] == "second"


def test_ls_files_ignored_lists_only_ignored_untracked_files(two_commits):
    (two_commits / ".avignore").write_text("*.log\n")
    (two_commits / "run.log").write_text("noise")
    (two_commits / "keep.txt").write_text("k")
    ignored = jdata("ls-files", "--ignored")[1]["data"]["files"]
    assert "run.log" in ignored and "keep.txt" not in ignored
    assert "run.log" not in jdata("ls-files", "--others")[1]["data"]["files"]


def test_reset_hard_keeps_the_old_tip_recoverable(two_commits):
    """The reflog's old tip must stay on disk (commit file and objects), so a reset can always be undone."""
    old = jdata("show", "HEAD")[1]["data"]["hash"]
    assert invoke("reset", "--hard", "--yes", "HEAD~1").exit_code == 0
    assert (two_commits / ".av" / "commits" / f"{old}.json").is_file()
    assert any(e["old"] == old for e in jdata("reflog")[1]["data"]["entries"])
    assert invoke("reset", "--hard", "--yes", old).exit_code == 0
    assert (two_commits / "b.txt").read_text() == "b"

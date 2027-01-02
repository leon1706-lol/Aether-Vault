"""branch / checkout / restore / log / stash / push / show / revert / reset / reflog / ls-* in a real scratch repo."""
import json
import os

import pytest
from click.testing import CliRunner

from python.av_engine import sync
from python.av_cli.main import cli


def av(*args, **kw):
    return CliRunner().invoke(cli, list(args), **kw)


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    from python.av_engine.client import VaultClient

    monkeypatch.setattr(VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, name, text, message):
    (repo / name).write_text(text)
    assert av("add", name).exit_code == 0
    return data(av("--output", "json", "commit", "-m", message, "--no-upload"))


def test_commit_legacy_metric_flags(repo):
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    made = data(av("--output", "json", "commit", "-m", "m", "--no-upload", "--metric-sharpe", "1.5", "--metric-drawdown", "0.2"))
    assert made is not None
    shown = data(av("--output", "json", "show"))
    assert shown["metrics"]["sharpe"] == 1.5 and shown["metrics"]["drawdown"] == 0.2


def test_branch_create_validate_and_list(repo):
    assert "Created branch 'early'" in av("branch", "early").output
    commit(repo, "a.txt", "1", "first")
    assert data(av("--output", "json", "branch", "dev"))["at"]
    assert av("branch", "dev").exit_code == 15
    assert av("branch", "bad/name").exit_code == 15
    assert av("branch", "..").exit_code == 15
    listed = data(av("--output", "json", "branch"))["branches"]
    assert {b["name"] for b in listed} >= {"main", "dev", "early"}
    assert "* main" in av("branch").output
    early = data(av("--output", "json", "branch", "fresh"))
    assert early["created"] == "fresh"


def test_checkout_log_restore(repo):
    commit(repo, "a.txt", "one", "first")
    commit(repo, "a.txt", "two", "second")
    assert av("checkout", "nonsense-ref").exit_code == 15
    log = av("log", "--limit", "5").output
    assert "second" in log and "first" in log
    assert av("checkout", "HEAD~1").exit_code == 0
    assert (repo / "a.txt").read_text() == "one"
    assert av("checkout", "main").exit_code == 0 and (repo / "a.txt").read_text() == "two"
    assert av("restore", "--source", "HEAD~1", "a.txt").exit_code == 0 and (repo / "a.txt").read_text() == "one"
    assert av("restore", "--source", "HEAD~1", "../outside.txt").exit_code == 15
    assert av("restore", "--source", "deadbeef", "a.txt").exit_code == 15


def test_log_without_commits(repo):
    assert "No commits yet" in av("log").output
    assert data(av("--output", "json", "log"))["commits"] == []


def test_stash_roundtrip(repo):
    commit(repo, "a.txt", "one", "first")
    assert "No stashes" in av("stash", "list").output
    assert data(av("--output", "json", "stash", "list"))["stashes"] == []
    assert "No stashes to drop" in av("stash", "drop").output
    assert data(av("--output", "json", "stash", "drop"))["reason"] == "not_found"
    (repo / "a.txt").write_text("dirty")
    saved = data(av("--output", "json", "stash", "push", "-m", "wip"))
    assert saved["stashed"] and (repo / "a.txt").read_text() == "one"
    listing = av("stash", "list").output
    assert "wip" in listing and "stash@{0}" in listing
    stashes = data(av("--output", "json", "stash", "list"))["stashes"]
    assert stashes[0]["message"] == "wip"
    sid = stashes[0]["id"]
    assert "Applied" in av("stash", "apply").output and (repo / "a.txt").read_text() == "dirty"
    assert "No stash found matching 'no-such'" in av("stash", "apply", "no-such").output
    assert "No stash found matching 'zzz'" in av("stash", "drop", "zzz").output
    (repo / "a.txt").write_text("one")
    popped = data(av("--output", "json", "stash", "pop", sid))
    assert popped["deleted"] is True and (repo / "a.txt").read_text() == "dirty"
    assert "No stashes" in av("stash", "list").output
    (repo / "a.txt").write_text("again")
    av("stash", "-m", "via group")
    assert "Dropped stash" in av("stash", "drop").output
    (repo / "a.txt").write_text("again")
    assert data(av("--output", "json", "stash", "push"))["stashed"]
    assert data(av("--output", "json", "stash", "drop"))["dropped"] is True


def test_push_report_lines(repo, monkeypatch):
    base = {"remote": "origin", "reachable": True, "drained": 2, "tags_pushed": 1, "tag_conflicts": ["v1"],
            "still_queued": 3, "tags_queued": 4}
    monkeypatch.setattr(sync, "push_queued", lambda root, **k: dict(base))
    text = av("push").output
    assert "Pushed 2 commit(s)" in text and "Pushed 1 tag(s)" in text and "'v1' already exists" in text
    assert "3 commit(s) still pending" in text and "4 tag(s) still pending" in text
    monkeypatch.setattr(sync, "push_queued", lambda root, **k: {**base, "reachable": False})
    assert "not reachable" in av("push").output
    monkeypatch.setattr(sync, "push_queued", lambda root, **k: {**base, "reachable": None})
    assert "Nothing pending" in av("push").output
    assert data(av("--output", "json", "push"))["remote"] == "origin"


def test_show_variants(repo):
    commit(repo, "a.txt", "one", "first")
    commit(repo, "b.txt", "two", "second")
    assert av("tag", "-m", "annotated tag", "v1").exit_code == 0
    text = av("show", "HEAD").output
    assert "commit " in text and "Author:" in text and "second" in text
    assert av("show", "--name-only", "HEAD").output.strip() == "b.txt"
    assert "commit " not in av("show", "--stat").output
    tagged = av("show", "v1").output
    assert "tag v1" in tagged and "annotated tag" in tagged and "None" not in tagged
    assert data(av("--output", "json", "show", "v1"))["tag"]["message"] == "annotated tag"
    assert av("show", "unknownrev").exit_code == 15


def test_revert_flows(repo):
    commit(repo, "a.txt", "one", "first")
    commit(repo, "a.txt", "two", "second")
    assert av("revert", "--mainline", "5", "HEAD").exit_code == 15
    no_commit = av("revert", "--no-commit", "HEAD")
    assert no_commit.exit_code == 0 and "run `av commit`" in no_commit.output and (repo / "a.txt").read_text() == "one"
    av("reset", "--hard", "--yes", "HEAD")
    reverted = data(av("--output", "json", "revert", "HEAD"))
    assert reverted["commit"] and (repo / "a.txt").read_text() == "one"
    commit(repo, "a.txt", "four", "fourth")
    (repo / "a.txt").write_text("dirty")
    assert av("revert", "HEAD").exit_code == 15
    assert av("revert", "HEAD~2").exit_code == 14


def test_revert_on_empty_branch_and_conflict(repo):
    assert av("revert", "HEAD").exit_code == 15
    commit(repo, "a.txt", "one", "first")
    commit(repo, "a.txt", "two", "second")
    commit(repo, "a.txt", "three", "third")
    conflict = av("--output", "json", "revert", "HEAD~1")
    assert conflict.exit_code == 14 and json.loads(conflict.output)["error"]["code"] == "merge_conflict"
    body = json.loads(conflict.output)["error"]["data"]
    assert body["conflicts"] == ["a.txt"] and body["conflict_count"] == 1
    assert {"commit", "head", "commit_run_id", "head_run_id", "remediation"} <= set(body)
    assert av("revert", "HEAD~1").exit_code == 14  # text mode lists the paths and still exits 14


def test_reset_modes_and_reflog_and_ls(repo):
    commit(repo, "a.txt", "one", "first")
    commit(repo, "a.txt", "two", "second")
    assert av("reset", "--soft", "HEAD~1").exit_code == 0
    assert av("reset", "--mixed", "HEAD").exit_code == 0
    (repo / "a.txt").write_text("three")
    assert av("reset", "--hard", "HEAD~0").exit_code == 15
    assert av("reset", "--hard", "--yes", "HEAD").exit_code == 0 and (repo / "a.txt").read_text() == "one"
    assert "HEAD@{0}" in av("reflog").output
    assert av("ls-files").exit_code == 0
    (repo / "new.txt").write_text("n")
    assert "new.txt" in av("ls-files", "--others").output
    (repo / "a.txt").write_text("changed")
    assert "a.txt" in av("ls-files", "--modified").output
    os.remove(repo / "a.txt")
    assert "a.txt" in av("ls-files", "--deleted").output
    assert av("ls-files", "--ignored").exit_code == 0
    av("add", "new.txt")
    assert "new.txt" in av("ls-files", "--staged").output
    tree = av("ls-tree", "HEAD").output
    assert "a.txt" in tree
    assert "a.txt" in av("ls-tree", "-r", "HEAD").output
    assert av("ls-tree", "HEAD", "no-such-dir").output == ""


def test_reflog_empty_and_detached_reset(repo):
    assert "No reflog entries" in av("reflog", "refs/heads/nothing").output
    commit(repo, "a.txt", "one", "first")
    assert av("checkout", "HEAD").exit_code == 0
    head = (repo / ".av" / "HEAD").read_text()
    (repo / ".av" / "HEAD").write_text(head.split()[-1].split("/")[-1] if head.startswith("ref:") else head)
    assert av("reset", "HEAD").exit_code == 15

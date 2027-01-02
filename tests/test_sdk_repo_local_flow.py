"""av_sdk.Repo local-surface behaviour on a real scratch repo: tags, show, log, semantic diff."""
import pytest
from click.testing import CliRunner

from python.av_cli.main import cli
from python.av_sdk import Repo
from python.av_sdk import SDKError


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    from python.av_engine.client import VaultClient

    monkeypatch.setattr(VaultClient, "server_available", lambda self: False)
    import av_engine.client as installed_client

    monkeypatch.setattr(installed_client.VaultClient, "server_available", lambda self: False)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    with Repo(tmp_path) as r:
        yield r, tmp_path


def commit(r, root, name, text, message):
    (root / name).write_text(text)
    r.add(name)
    return r.commit(message, no_upload=True)


def test_log_and_branch_walk(repo):
    r, root = repo
    assert r.log() == []
    commit(r, root, "a.txt", "1", "first")
    commit(r, root, "a.txt", "2", "second")
    rows = r.log(limit=5)
    assert [x["message"] for x in rows] == ["second", "first"]
    assert rows[0]["parents"] == [rows[1]["hash"]] and rows[0]["short"] == rows[0]["hash"][:7]
    assert len(r.log(limit=1)) == 1
    assert r.log(branch="main")[0]["message"] == "second"
    assert r.log(branch="ghost") == []


def test_tags_show_and_errors(repo):
    r, root = repo
    commit(r, root, "a.txt", "1", "first")
    made = r.tag("v1", message="note")
    assert made
    assert [t["name"] for t in r.tags("v*")] == ["v1"]
    assert r.show("v1")["tag"]["message"] == "note"
    with pytest.raises(SDKError) as dup:
        r.tag("v1")
    assert dup.value.code == "validation"
    with pytest.raises(SDKError) as bad:
        r.tag("bad name!")
    assert bad.value.code == "validation"
    with pytest.raises(SDKError):
        r.show("nonsense")
    assert r.delete_tag("v1") is not None
    with pytest.raises(SDKError):
        r.delete_tag("v1")


def test_diff_semantic_targets(repo):
    r, root = repo
    first = commit(r, root, "a.txt", "1", "first")["hash"]
    second = commit(r, root, "b.txt", "2", "second")["hash"]
    head = r.diff_semantic()
    assert head["target"] == second and head["base"] == first
    assert [e["path"] if isinstance(e, dict) else e for e in head["files"]["added"]] == ["b.txt"]
    root_diff = r.diff_semantic(first)
    assert root_diff["base"] is None and root_diff["target"] == first and root_diff["summary"]
    missing = r.diff_semantic("f" * 64)
    assert missing["target"] is None

"""Remaining one-line gaps in small CLI helpers and remote-admin commands."""
import ast
import json
import types

import pytest
from click.testing import CliRunner

from python.av_cli import (cmd_token, cmd_user, exceptions, fsutil, history, perfprofile, remotes,
                           revparse, signing)
from python.av_areas.system.service.graph import CodeVisitor
from python.av_cli.main import cli
from av_engine import remote


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


class _Session:
    def __init__(self, status):
        self.status = status

    def post(self, *_a, **_k):
        return types.SimpleNamespace(status_code=self.status, text="", json=lambda: {})


def _fake_client(status):
    return types.SimpleNamespace(server_url="http://x", session=_Session(status))


@pytest.mark.parametrize("module,args", [(cmd_user, ["user", "create", "bob"]), (cmd_token, ["token", "create", "ci"])])
def test_remote_admin_commands_report_a_rejected_credential(repo, monkeypatch, module, args):
    monkeypatch.setattr(remote, "registry", lambda _root: _fake_client(401))
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == 12
    assert json.loads(result.output)["error"]["code"] == "auth_failed"


def test_key_listing_skips_archive_entries_without_a_public_key(tmp_path):
    (signing.archived_keys_dir(tmp_path) / "old").mkdir(parents=True)
    assert signing.list_keys(tmp_path) == []


def test_revision_walk_stops_when_a_step_runs_off_history():
    assert revparse.walk("a", [("~", 1), ("^", 1)], lambda _c: []) is None
    assert revparse.walk("a", [("^", 2)], lambda _c: ["p"]) is None
    assert revparse.walk(None, [("~", 1)], lambda _c: ["p"]) is None


def test_duplicate_remote_rename_is_refused():
    cfg = {"remotes": {"a": {"url": "http://a"}, "b": {"url": "http://b"}}}
    with pytest.raises(remotes.RemoteConfigError, match="already exists"):
        remotes.rename_remote(cfg, "a", "b")


def test_set_profile_replaces_a_non_object_config(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text("[1, 2]")
    monkeypatch.setattr(perfprofile, "_config_path", lambda: cfg)
    perfprofile.set_profile(perfprofile.PROFILE_NAMES[0])
    assert isinstance(json.loads(cfg.read_text()), dict)


def test_history_walk_stops_at_a_missing_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "load_commit_local", lambda _r, _h: None)
    assert history.walk_history(tmp_path, "abc", 5) == []


def test_call_name_is_unknown_for_a_computed_receiver():
    node = ast.parse("f().g").body[0].value
    assert CodeVisitor().get_name(node) is None


def test_exception_message_is_styled_as_an_error():
    text = exceptions.AetherVaultException("boom").format_message()
    assert "Error: boom" in text


def test_read_text_with_retry_reads_a_file(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("hi", encoding="utf-8")
    assert fsutil.read_text_with_retry(f) == "hi"

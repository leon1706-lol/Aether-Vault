"""Remaining CLI gaps: scheduler listing, offline blackboard, missing-commit validation."""
import json
import types

import pytest
from click.testing import CliRunner

from av_areas.vault.service import history_view
from av_core.errors import AVError
from python.av_engine import handoff
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402
from av_engine import remote


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def test_scheduler_queue_lists_running_runs(repo, monkeypatch):
    rows = [{"id": "abcdef123456", "name": "sweep", "metrics_summary": {"loss": 0.5}}]
    resp = types.SimpleNamespace(status_code=200, json=lambda: {"queue": rows})
    client = types.SimpleNamespace(server_url="http://x", server_available=lambda: True,
                                   session=types.SimpleNamespace(get=lambda *_a, **_k: resp))
    monkeypatch.setattr(remote, "registry", lambda _r: client)
    result = CliRunner().invoke(cli, ["scheduler", "queue"])
    assert result.exit_code == 0
    assert "abcdef12" in result.output and "loss=0.5" in result.output


def test_blackboard_requires_a_reachable_registry(repo):
    result = CliRunner().invoke(cli, ["--output", "json", "blackboard", "list"])
    assert result.exit_code == 13
    assert json.loads(result.output)["error"]["code"] == "unreachable_queued"


def test_commit_of_rejects_a_revision_that_is_not_stored(repo, monkeypatch):
    monkeypatch.setattr(history_view, "resolve_rev", lambda _r, rev: rev)
    monkeypatch.setattr(handoff, "load_commit", lambda _r, _h: None)
    with pytest.raises(AVError) as exc:
        history_view.commit_of(repo, "deadbeef")
    assert exc.value.code == "validation"


def test_diff_rejects_an_unknown_commit(repo, monkeypatch):
    patch_engine(monkeypatch, "resolve_rev", lambda _r, rev: rev)
    monkeypatch.setattr(handoff, "load_commit", lambda _r, _h: None)
    result = CliRunner().invoke(cli, ["--output", "json", "diff", "deadbeef", "--from", "cafebabe"])
    assert result.exit_code == 15
    assert "Unknown ref or commit" in json.loads(result.output)["error"]["message"]

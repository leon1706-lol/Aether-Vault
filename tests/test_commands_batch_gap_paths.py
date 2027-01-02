"""strategy/shell/diff/card/admin/tools/freeze, sandbox local driver and the low-memory runner: remaining text and failure branches."""
import json
import types

import pytest
from click.testing import CliRunner

from python.av_areas.system.service import lowmem as lowmem_tests
from python.av_cli.main import cli
from av_engine import remote


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "a.txt").write_text("1")
    av("add", "a.txt")
    assert av("commit", "-m", "m", "--no-upload").exit_code == 0
    return tmp_path


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class Client:
    server_url = "http://reg"

    def __init__(self, online=True, uploads=True, reply=None):
        self.online, self.uploads, self.reply = online, uploads, reply or Resp(200, {"entries": []})
        self.session = types.SimpleNamespace(get=lambda url, params=None: self.reply, post=lambda url, json=None: self.reply)

    def server_available(self):
        return self.online

    def upload_object(self, path, object_id):
        return self.uploads


def test_strategy_show_offline_unknown_and_text(repo, monkeypatch):
    monkeypatch.setattr(remote, "registry", lambda root: Client(online=False))
    assert av("strategy", "show", "e1").exit_code == 13
    entry = {"id": "e1", "technique": "warmup", "outcome": "helped"}
    monkeypatch.setattr(remote, "registry", lambda root: Client(reply=Resp(200, {"entries": [entry]})))
    assert "warmup — helped" in av("strategy", "show", "e1").output
    assert av("strategy", "show", "nope").exit_code == 15


def test_completion_json_and_help_for_a_leaf_command(repo):
    assert json.loads(av("--output", "json", "completion", "powershell").output)["data"]["shell"] == "powershell"
    assert "has no subcommand" in av("help", "status", "extra").output


def test_diff_with_an_unknown_ref_and_between_two_refs(repo):
    assert av("diff", "--from", "HEAD", "HEAD").exit_code == 0
    assert av("diff", "--from", "HEAD", "no-such-thing").exit_code == 15


def test_card_commit_outside_the_repository(repo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "card.md"
    assert "inside the repository" in av("card", "model", "HEAD", "--out", str(outside), "--commit", "--no-inspect").output
    out = av("card", "model", "HEAD", "--out", "MODEL_CARD.md", "--commit", "--no-inspect").output
    assert "and committed it as" in out


def test_backup_verify_flags_an_unknown_migration_head(repo, tmp_path):
    backup = tmp_path / "bk"
    backup.mkdir()
    (backup / "db.sql").write_bytes(b"d")
    (backup / "objects.tar").write_bytes(b"o")
    import hashlib

    manifest = {"schema": "backup-manifest-1.0", "alembic_head": "no-such-head",
                "database": {"file": "db.sql", "sha256": hashlib.sha256(b"d").hexdigest(), "bytes": 1},
                "objects": {"file": "objects.tar", "sha256": hashlib.sha256(b"o").hexdigest(), "bytes": 1}}
    (backup / "manifest.json").write_text(json.dumps(manifest))
    out = av("admin", "backup", "verify", str(backup))
    assert out.exit_code == 15 and "not in this build's known migration chain" in out.output
    manifest["alembic_head"] = None
    from python.av_server.database import _alembic_config
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    manifest["alembic_head"] = head
    (backup / "manifest.json").write_text(json.dumps(manifest))
    assert "Backup verified" in av("admin", "backup", "verify", str(backup)).output


def test_tool_manifest_publishing_failures(repo, monkeypatch):
    monkeypatch.setattr(remote, "registry", lambda root: Client(online=False))
    assert "cannot publish" in av("tools", "manifest", "set", "imp-1", "--network", "none", "--publish").output
    monkeypatch.setattr(remote, "registry", lambda root: Client(uploads=False))
    assert "Failed to upload" in av("tools", "manifest", "set", "imp-1", "--gpu", "--publish").output


def test_local_sandbox_ignores_a_corrupt_job_record(tmp_path):
    from python.av_areas.sandbox.adapters.local import LocalDriver

    driver = LocalDriver(tmp_path)
    driver.jobs_dir.mkdir(parents=True, exist_ok=True)
    driver._job_path("bad").write_text("{broken")
    assert driver._load("bad") is None


def test_lowmem_runner_chunking_and_filters(tmp_path, monkeypatch):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_a.py").write_text("def test_x():\n    pass\n")
    calls = []
    monkeypatch.setattr(lowmem_tests, "_collect_node_ids", lambda *a: calls.append(a) or [])
    monkeypatch.setattr(lowmem_tests, "available_mb", lambda: 10_000, raising=False)
    lowmem_tests.run_lowmem(tests, chunk_size=1, k_expr="x", files=["test_a.py"], echo=lambda line: None,
                            state_path=tmp_path / "state.json", resume=False)
    assert calls and calls[0][2] == "x"
    monkeypatch.undo()
    ids = lowmem_tests._collect_node_ids(tests / "test_a.py", tmp_path, "x", 120)
    assert len(ids) == 1 and ids[0].endswith("test_a.py::test_x")


def test_incident_rollback_in_text_mode(repo, monkeypatch):
    from av_areas.agents.service import freeze, promotion

    monkeypatch.setattr(freeze, "set_state", lambda request, context: {})
    invoked = []
    monkeypatch.setattr(promotion, "rollback",
                        lambda request, context: invoked.append(request.target_id) or {"active_improver_id": "v1"})
    assert "active improver version is now v1" in av("incident", "rollback").output
    assert invoked == [None]

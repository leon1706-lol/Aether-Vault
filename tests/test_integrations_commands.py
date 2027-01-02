"""`av graph`, `av handoff` (--publish/init/log/show), `av webui` and `av import-lightning`."""
import json
import types

import pytest
from click.testing import CliRunner

from python.av_engine import client as client_mod
from python.av_cli import docker_runtime
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.delenv("AV_RUN_ID", raising=False)
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "first", "--no-upload")
    return tmp_path


def test_graph_generation_and_obsidian(repo, monkeypatch):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))
    generated = data(av("--output", "json", "graph"))
    assert generated["generated"] is True and (repo / "Aether-Graph").is_dir()
    assert data(av("--output", "json", "graph"))["generated"] is False
    text = av("graph").output
    assert "open the following folder as a vault in Obsidian" in text and "Attempted to launch Obsidian." in text
    assert opened and opened[0].startswith("obsidian://open?path=")
    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(RuntimeError("no browser")))
    assert av("graph").exit_code == 0
    assert "Graph vault updated successfully." in av("graph", "--update").output


def test_handoff_snapshot_log_and_show(repo):
    assert "No handoff snapshots yet" in av("handoff", "log").output
    assert data(av("--output", "json", "handoff", "log"))["snapshots"] == []
    assert data(av("--output", "json", "handoff", "init"))["vault_dir"]
    assert "initialized" in av("handoff", "init").output
    notes = repo / "notes.txt"
    notes.write_text("be careful")
    written = av("handoff", "--note", "x", "--instructions-file", str(notes))
    assert written.exit_code == 0 and "Handoff snapshot written" in written.output and "Markdown log entry" in written.output
    as_json = data(av("--output", "json", "handoff", "--update"))
    assert as_json["published"] is False and as_json["avh_path"].endswith(".avh")
    entries = data(av("--output", "json", "handoff", "log"))["snapshots"]
    assert entries and entries == sorted(entries)
    assert entries[0] in av("handoff", "log").output
    shown = av("handoff", "show", entries[0][:10])
    assert shown.exit_code == 0 and shown.output.strip()
    assert data(av("--output", "json", "handoff", "show", entries[0][:10]))["snapshot_id"].startswith(entries[0][:10])
    assert "No snapshot found matching 'zzz'" in av("handoff", "show", "zzz").output
    assert av("--output", "json", "handoff", "show", "zzz").exit_code == 15


class Session:
    def __init__(self, status=200):
        self.status, self.posts = status, []

    def post(self, url, json=None, timeout=0):
        self.posts.append((url, json))
        return types.SimpleNamespace(status_code=self.status, text="nope")


def test_handoff_publish_paths(repo, monkeypatch):
    assert av("handoff", "--update", "--publish").exit_code == 15
    monkeypatch.setenv("AV_RUN_ID", "run-1234567890")
    unreachable = av("handoff", "--update", "--publish")
    assert unreachable.exit_code == 15 and "Registry unreachable" in unreachable.output
    session = Session()
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: True)
    monkeypatch.setattr(client_mod.VaultClient, "upload_object", lambda self, path, h: False)
    assert "Failed to upload the .avh object" in av("handoff", "--update", "--publish").output
    monkeypatch.setattr(client_mod.VaultClient, "upload_object", lambda self, path, h: True)
    original_init = client_mod.VaultClient.__init__

    def init(self, *a, **k):
        original_init(self, *a, **k)
        self.session = session

    monkeypatch.setattr(client_mod.VaultClient, "__init__", init)
    ok = av("handoff", "--update", "--publish")
    assert ok.exit_code == 0 and "Published: run run-1234" in ok.output and session.posts[0][0].endswith("/api/runs/run-1234567890/avh")
    assert data(av("--output", "json", "handoff", "--update", "--publish"))["run_id"] == "run-1234567890"
    session.status = 500
    assert "Failed to link the .avh to run" in av("handoff", "--update", "--publish").output


def test_webui_command(repo, monkeypatch):
    result = types.SimpleNamespace(success=True, already_running=False, backend_url="http://localhost:3000")
    monkeypatch.setattr(docker_runtime, "ensure_local_backend_running", lambda root, open_browser, rebuild: result)
    out = av("webui", "--rebuild").output
    assert "Web UI is running at http://localhost:3000" in out and "av webui --rebuild" in out
    result.already_running = True
    assert "av webui --rebuild" not in av("webui").output
    result.success = False
    assert av("webui").output.strip() == ""


def test_import_lightning_command(repo, monkeypatch):
    from av_areas.integrations.service import backfill

    imported = []
    monkeypatch.setattr(backfill, "_require", lambda kind: None)
    monkeypatch.setattr(backfill, "lightning_checkpoint",
                        lambda path, repo_root, tag: imported.append((path, repo_root, tag)))
    ckpt = repo / "m.ckpt"
    ckpt.write_bytes(b"x")
    assert "Imported Lightning checkpoint" in av("import-lightning", str(ckpt), "--tag", "t").output
    assert imported[0][2] == "t"


def test_code_graph_is_written_once_unless_updated(tmp_path):
    from av_areas.system import contracts
    from av_areas.system.service import graph_vault
    from av_core.operations import Context

    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    told = []
    context = Context(root=tmp_path, extra={"announce": told.append})
    assert graph_vault.write(contracts.CodeGraph(), context)["generated"] and told == [tmp_path / "Aether-Graph"]
    assert not graph_vault.write(contracts.CodeGraph(), context)["generated"] and len(told) == 1
    assert graph_vault.write(contracts.CodeGraph(update=True), Context(root=tmp_path))["generated"]


def test_webui_start_uses_the_source_root(tmp_path, monkeypatch):
    from av_areas.system import contracts
    from av_areas.system.service import docker, webui
    from av_core.operations import Context

    calls = []

    def running(root, **options):
        calls.append((root, options))
        return types.SimpleNamespace(success=True, already_running=False, backend_url="u")

    monkeypatch.setattr(docker, "ensure_local_backend_running", running)
    done = webui.start(contracts.OpenWebui(rebuild=True), Context(extra={"source_root": lambda: tmp_path}))
    assert done == {"success": True, "already_running": False, "backend_url": "u"}
    assert calls == [(tmp_path, {"open_browser": True, "rebuild": True})]

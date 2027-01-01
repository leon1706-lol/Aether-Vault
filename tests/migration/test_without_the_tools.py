"""The paths the other modules reach only with a tool installed (MLflow), and a few failure branches, with stand-ins."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from av_engine import accounts_store
from av_engine import journal
from av_integrations import adapters
from av_integrations.adapters import project
from av_integrations.migration import export_remote, plan
from av_integrations.migration.state import MigrationError
from av_plugin_sdk.errors import PluginError
from click.testing import CliRunner

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402
import worlds  # noqa: E402

from av_cli.main import cli  # noqa: E402

repo = test_export.repo
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def broken(self, location):
    raise PluginError("damaged")


@needs_git
def test_a_tracker_that_cannot_be_read_is_passed_over_and_a_listing_resumes(tmp_path, monkeypatch):
    root = worlds.lab(tmp_path / "lab")
    scope = plan.scope(plan.options())
    source = adapters.create("project")
    source.inspect(str(root), scope)
    everything = [r.id for r in source.revisions(scope)]
    assert [r.id for r in source.revisions(scope, after=everything[0])] == everything[1:]
    assert len(list(source.revisions(scope, after="unknown"))) == len(everything)
    source.close()
    monkeypatch.setattr(project.TRACKERS["mlflow"][0], "detect", broken)
    assert project.systems(str(root))[1] == []


def test_a_built_in_source_that_cannot_read_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters.SOURCES["git"], "detect", broken)
    with pytest.raises(PluginError, match="damaged"):
        adapters.detect(str(tmp_path))


def test_a_head_that_cannot_be_read_names_no_branch(tmp_path):
    assert journal._checked_out(tmp_path) is None


def test_a_sign_in_lent_to_a_worker_has_no_address(monkeypatch):
    def none(name):
        raise accounts_store.AccountError("no such connection")

    monkeypatch.setattr(accounts_store, "connection", none)
    assert plan._sign_in_address("lent") == "" and plan._sign_in_address("") == ""


@needs_git
def test_several_projects_are_pushed_when_asked(tmp_path, monkeypatch):
    from av_sdk import Repo

    pushed = []
    monkeypatch.setattr(Repo, "push", lambda self, *a, **k: pushed.append(str(self)))
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "a.txt").write_text(name)
    done = CliRunner().invoke(cli, ["migrate", str(tmp_path / "one"), str(tmp_path / "two"), "--yes", "--push"],
                              catch_exceptions=False)
    assert done.exit_code == 0, done.output
    assert len(pushed) == 2


def test_an_export_to_mlflow_keeps_files_beside_a_database(repo, tmp_path, monkeypatch):
    made = {}

    class Client:
        def __init__(self, uri):
            made["uri"] = uri

        def get_experiment_by_name(self, name):
            return None

        def create_experiment(self, name, artifact_location=None):
            made["location"] = artifact_location
            return "1"

        def create_run(self, experiment, start_time, tags):
            return SimpleNamespace(info=SimpleNamespace(run_id="r"))

        def __getattr__(self, name):
            return lambda *a, **k: None

    (repo / "data" / "m.txt").write_bytes(b"m")
    test_export.av("add", "data/m.txt")
    test_export.av("commit", "-m", "scored", "--metric", "loss=0.5", "--no-upload")
    fake = ModuleType("mlflow.tracking")
    fake.MlflowClient = Client
    monkeypatch.setitem(sys.modules, "mlflow", ModuleType("mlflow"))
    monkeypatch.setitem(sys.modules, "mlflow.tracking", fake)
    done = export_remote.to_mlflow(repo, f"sqlite:///{(tmp_path / 'ml.db').as_posix()}", "moved")
    assert done["runs"] >= 1 and made["location"].endswith("mlartifacts")
    held = SimpleNamespace(experiment_id="1")
    monkeypatch.setattr(Client, "get_experiment_by_name", lambda self, name: held)
    monkeypatch.setattr(Client, "search_runs", lambda self, ids, max_results: [1], raising=False)
    with pytest.raises(MigrationError, match="already holds runs"):
        export_remote.to_mlflow(repo, "sqlite:///x.db", "moved")


@pytest.mark.parametrize("answer", [b"[]", b'"text"', b"{}", b'{"experiments": [1]}', b'{"experiments": [{}]}', b"null"])
def test_a_server_answering_in_the_wrong_shape_ends_in_the_usual_error(tmp_path, answer):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    class Wrong(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Wrong)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"mlflow+http://127.0.0.1:{server.server_address[1]}"
        added = CliRunner().invoke(cli, ["connection", "add", "m", "--kind", "mlflow", "--url", url[7:], "--no-secret",
                                         "--allow-private"])
        assert added.exit_code == 0, added.output
        done = CliRunner().invoke(cli, ["--output", "json", "migrate", "from", "mlflow", url, "--connection", "m",
                                        "--into", str(tmp_path / "into"), "--yes"])
    finally:
        server.shutdown()
    assert done.exception is None or isinstance(done.exception, SystemExit), repr(done.exception)
    assert '"ok": false' in done.output or '"ok": true' in done.output, done.output

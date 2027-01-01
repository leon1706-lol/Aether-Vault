"""canary/sandbox/plan/inspect: registry-backed text output and the failure branches."""
import json
import types

import pytest
from click.testing import CliRunner

from av_areas.agents.rules import PLAN_KEYS
from python.av_areas.runs.service import reports as report_service
from python.av_areas.evaluation.command import canary as cmd_canary
from python.av_cli import cmd_plan, cmd_sandbox
from python.av_cli.main import cli
from av_engine import remote

np = pytest.importorskip("numpy")


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body or {}, text

    def json(self):
        return self._body


class Client:
    server_url = "http://reg"

    def __init__(self, routes, online=True, uploads=True):
        self.routes, self.online, self.uploads, self.posted = routes, online, uploads, []
        self.session = types.SimpleNamespace(get=self.get, post=self.post)

    def server_available(self):
        return self.online

    def upload_object(self, path, object_id):
        return self.uploads

    def download_object(self, object_id, dest):
        return False

    def _find(self, url):
        for key, value in self.routes.items():
            if url.endswith(key):
                return value
        return Resp(404)

    def get(self, url, params=None):
        return self._find(url)

    def post(self, url, json=None):
        self.posted.append((url, json))
        return self._find(url)


def patch(monkeypatch, module, client):
    monkeypatch.setattr(remote, "registry", lambda root: client)
    return client


def test_canary_registry_file_and_listing(repo, monkeypatch):
    path = cmd_canary.registry_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken")
    assert cmd_canary.load_registry(repo) == {}
    suite = repo / "suite.json"
    suite.write_text("{broken")
    assert "not valid JSON" in av("canary", "register", "c", str(suite)).output
    suite.write_text('{"checks": [{"name": "n", "metric": "loss", "op": "<", "threshold": 2}]}')
    assert av("canary", "register", "c", str(suite)).exit_code == 0
    assert "c: " in av("canary", "list").output


def test_canary_run_reports_results_and_exits_nonzero_on_failure(repo, monkeypatch):
    suite = repo / "suite.json"
    suite.write_text('{"checks": [{"name": "n", "metric": "loss", "op": "<", "threshold": 2}]}')
    av("canary", "register", "c", str(suite))
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "m", "--no-upload", "--metric", "loss=5")
    client = patch(monkeypatch, cmd_canary, Client({"canary-results": Resp(200)}))
    out = av("canary", "run", "c", "--improver", "imp-1")
    assert out.exit_code == 15 and "FAIL" in out.output and "[FAIL] n: 5 < 2" in out.output
    assert client.posted and client.posted[0][1]["passed"] is False
    client.uploads = False
    assert av("canary", "run", "c", "--improver", "imp-1").exit_code == 15
    import python.av_engine.casobj as casobj

    monkeypatch.setattr(casobj, "read_object", lambda root, oid: None)
    assert "missing locally" in av("canary", "run", "c").output


def test_canary_status_and_the_promotion_gate(repo, monkeypatch):
    patch(monkeypatch, cmd_canary, Client({"canary-results": Resp(200, {"canary_results": []})}))
    assert "No canary results" in av("canary", "status", "--improver", "i" * 12).output
    patch(monkeypatch, cmd_canary, Client({"canary-results": Resp(200, {"canary_results": [{"passed": True, "created_at": "now"}]})}))
    assert "PASS — now" in av("canary", "status", "--improver", "i" * 12).output
    patch(monkeypatch, cmd_canary, Client({}, online=False))
    assert av("canary", "status", "--improver", "i").exit_code == 13
    client = Client({"canary-results": Resp(500)})
    assert cmd_canary.latest_canary_passed(repo, client, "p", "i") is False
    assert av("canary", "status").exit_code == 15


def test_sandbox_mount_parsing_and_cancel_reporting(repo, monkeypatch):
    with pytest.raises(SystemExit):
        cmd_sandbox._parse_mount("/a:/b:zz")
    from python.av_areas.sandbox.adapters import base

    class Driver:
        def cancel(self, job_id):
            return True

    monkeypatch.setattr(base, "get_driver", lambda name, root: Driver())
    client = patch(monkeypatch, cmd_sandbox, Client({"status": Resp(200)}))
    assert "cancelled" in av("sandbox", "cancel", "j1", "--driver", "local").output
    assert client.posted[0][1]["state"] == "cancelled"


def test_replay_actions_prints_the_log_and_its_replay_results(repo, monkeypatch):
    import python.av_engine.casobj as casobj

    doc = {"actions": [{"action": "train", "actor": "agent", "ts": "t0", "command": ["echo", "1"]},
                       {"action": "think", "actor": "agent"}]}
    monkeypatch.setattr(casobj, "read_object", lambda root, oid: doc)
    routes = {"api/action-logs": Resp(200, {"action_logs": [{"id": "abcdefghij", "object_id": "o" * 64}]})}
    patch(monkeypatch, cmd_sandbox, Client(routes))
    from types import SimpleNamespace

    from python.av_areas.sandbox.adapters import base
    from python.av_areas.sandbox.service import replay_policy

    monkeypatch.setattr(replay_policy, "log_signer_problem", lambda doc, root: None)
    monkeypatch.setattr(base, "get_driver", lambda name, root: SimpleNamespace(
        submit=lambda spec: SimpleNamespace(state="succeeded", exit_code=0)))
    out = av("replay-actions", "run-9", "--execute", "--driver", "docker", "--yes").output
    assert "Action log abcdefghij (2 action(s)):" in out and "[t0] agent: train" in out
    assert "Replay results:" in out and "#0 train" in out


def test_plan_validation_text_and_registry_failures(repo, monkeypatch):
    doc = repo / "plan.json"
    doc.write_text('{"hypotheses": 1, "stop_rules": 2}')
    out = av("plan", "validate", str(doc)).output
    assert "Issues:" in out and "'hypotheses' must be a list" in out and "'stop_rules' must be a list" in out
    doc.write_text("[1]")
    assert "plan document must be a JSON object" in av("plan", "validate", str(doc)).output
    doc.write_text(json.dumps({k: [] for k in PLAN_KEYS}))
    assert "looks complete" in av("plan", "validate", str(doc)).output
    doc.write_text("{broken")
    assert "not valid JSON" in av("plan", "validate", str(doc)).output
    doc.write_text("{}")
    patch(monkeypatch, cmd_plan, Client({}, uploads=False))
    assert av("plan", "create", str(doc)).exit_code == 13
    patch(monkeypatch, cmd_plan, Client({"api/plans": Resp(500, text="no")}))
    assert "rejected" in av("plan", "create", str(doc)).output
    patch(monkeypatch, cmd_plan, Client({"api/plans": Resp(200, {"id": "p1"})}))
    assert "Plan p1 created." in av("plan", "create", str(doc)).output


def test_plan_show_downloads_a_missing_document(repo, monkeypatch):
    import python.av_engine.casobj as casobj

    calls = []

    def read(root, oid):
        calls.append(oid)
        return None if len(calls) == 1 else {"hypotheses": []}

    monkeypatch.setattr(casobj, "read_object", read)
    client = patch(monkeypatch, cmd_plan, Client({"api/plans/p1": Resp(200, {"id": "p1", "object_id": "o" * 64})}))
    client.download_object = lambda oid, dest: True
    assert "hypotheses" in av("plan", "show", "p1").output


def test_inspect_text_rows_units_and_truncation(repo, monkeypatch):
    from python.av_engine.sci import arrays, formats, units

    np.savez(repo / "d.npz", a=np.arange(4.0), b=np.arange(4.0), c=np.arange(4.0))
    rows = iter([
        {"name": "a", "shape": (4,), "dtype": "float64", "units": "m", "mean": 1.0, "min": 0.0, "max": 3.0, "std": 1.0,
         "nan": 1, "inf": 0},
        {"name": "b", "shape": (), "dtype": "float64", "units": "bad", "nan": 0, "inf": 0},
    ])
    monkeypatch.setattr(arrays, "describe", lambda arr, stats: next(rows))

    def dimensionality(text):
        if text == "bad":
            raise formats.SciError("unknown unit")
        return "length"

    monkeypatch.setattr(units, "dimensionality", dimensionality)
    out = av("inspect", "d.npz", "--units", "--max-arrays", "2").output
    assert "[m]" in out and "nan=1 inf=0" in out and "... 1 more" in out and "scalar" in out
    assert av("inspect", "missing.npz").exit_code == 15
    assert av("inspect", "HEAD~1:nope.npz").exit_code == 15
    assert av("inspect", "zzzz:nope.npz").exit_code == 15


def test_inspect_cleans_up_when_a_committed_file_cannot_be_restored(repo, monkeypatch):
    (repo / "a.npz").write_bytes(b"x")
    av("add", "a.npz")
    av("commit", "-m", "m", "--no-upload")
    monkeypatch.setattr(report_service, "read_committed_to_temp", lambda *a: (_ for _ in ()).throw(RuntimeError("restore failed")))
    result = av("inspect", "HEAD:a.npz")
    assert result.exit_code != 0 and "restore failed" in str(result.exception)

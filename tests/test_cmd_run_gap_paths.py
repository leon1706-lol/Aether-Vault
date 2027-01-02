"""cmd_run: show/list rendering, integrity-check, branch-policy and auto-stop-check against a scripted registry session."""
import json

import pytest
from click.testing import CliRunner

from python.av_areas.runs.service import runs as run_service
from python.av_cli.main import cli
from av_engine import remote


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body if body is not None else {}
        self.text = ""

    def json(self):
        return self._body


class Session:
    def __init__(self, routes):
        self.routes, self.posts = routes, []

    def _answer(self, url, params=None):
        for key, value in self.routes.items():
            if url.endswith(key):
                if callable(value):
                    return value(params or {})
                return value
        return Resp(404)

    def get(self, url, params=None, **kw):
        return self._answer(url, params)

    def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        return self._answer(url, json)


class FakeClient:
    server_url = "http://reg"

    def __init__(self, routes, available=True):
        self.session, self._available = Session(routes), available

    def server_available(self):
        return self._available


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def use(monkeypatch, routes, available=True):
    fake = FakeClient(routes, available)
    monkeypatch.setattr(remote, "registry", lambda root: fake)
    return fake


def av(*args, json_mode=False):
    argv = (["--output", "json"] if json_mode else []) + list(args)
    return CliRunner().invoke(cli, argv)


def test_finish_survives_a_registry_that_raises(repo, monkeypatch):
    assert av("run", "start", "r1").exit_code == 0

    class Boom(FakeClient):
        pass

    fake = use(monkeypatch, {})
    fake.session.post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    assert av("run", "finish", "--metric", "loss=1", json_mode=True).exit_code == 0


def test_run_list_prints_rows_and_the_empty_notice(repo, monkeypatch):
    rows = [{"id": "abcdef123456", "status": "completed", "name": "a", "kind": "eval",
             "metrics_summary": {"loss": 1, "acc": 2}},
            {"id": "ffffffff0000", "status": "running", "name": None}]
    use(monkeypatch, {"/api/runs": Resp(200, {"runs": rows})})
    out = av("run", "list")
    assert "abcdef12" in out.output and "loss=1" in out.output and "ffffffff" in out.output
    use(monkeypatch, {"/api/runs": Resp(500)})
    assert "No runs on the registry yet." in av("run", "list").output


def test_run_show_renders_every_section(repo, monkeypatch):
    body = {"id": "r-1", "status": "completed", "kind": "eval", "name": "n", "improver_id": "i" * 20,
            "code_pointer": {"git_sha": "a" * 40, "git_remote": "origin", "dirty": True},
            "metrics_summary": {"loss": 0.5}, "commit_hashes": ["a", "b"]}
    use(monkeypatch, {"/api/runs/r-1": Resp(200, body)})
    out = av("run", "show", "r-1").output
    assert "(eval)" in out and "improver:" in out and "(dirty)" in out and "loss: 0.5" in out and "commits: 2" in out
    use(monkeypatch, {"/api/runs/r-1": Resp(200, {**body, "code_pointer": {"git_sha": "b" * 40, "git_remote": "o"}})})
    assert "(clean)" in av("run", "show", "r-1").output


def test_integrity_check_flags_gaps_and_prints_them(repo, monkeypatch):
    routes = {
        "/api/runs/r-1": Resp(200, {"metrics_summary": {"loss": 1.0, "acc": 0.9, "text": "x"}}),
        "/api/eval/results": Resp(200, {"eval_results": [{"revealed": True, "score": {"loss": 2.0, "acc": 0.9}}]}),
        "/integrity-signals": Resp(200),
    }
    use(monkeypatch, routes)
    out = av("run", "integrity-check", "r-1", "--suite", "s1").output
    assert "gap flagged on: loss" in out and "loss: train=1.0 eval=2.0" in out
    routes["/api/eval/results"] = Resp(200, {"eval_results": [{"revealed": True, "score": {"loss": 1.0, "acc": 0.9}}]})
    assert "No large train/eval gaps detected." in av("run", "integrity-check", "r-1", "--suite", "s1").output


def test_branch_policy_roundtrip_and_error_paths(repo, monkeypatch):
    (repo / ".av" / "branch_policy.json").write_text("{not json")
    assert run_service.load_branch_policy(repo) == {}
    out = av("run", "branch-policy", "set", "--merge-if", "acc > 0.9", "--branch-if", "loss < 1", json_mode=True)
    assert out.exit_code == 0 and json.loads(out.output)["data"]["merge_if"]["threshold"] == 0.9
    assert av("run", "branch-policy", "set", "--abandon-if", "bad rule").exit_code == 15
    use(monkeypatch, {"/api/runs/r-1": Resp(200, {"metrics_summary": {"acc": 0.95, "loss": 0.5}})})
    check = av("run", "branch-policy", "check", "r-1")
    assert "Recommendation: MERGE" in check.output
    use(monkeypatch, {"/api/runs/r-1": Resp(404)})
    assert av("run", "branch-policy", "check", "r-1").exit_code == 15
    use(monkeypatch, {}, available=False)
    assert av("run", "branch-policy", "check", "r-1").exit_code == 13
    (repo / ".av" / "branch_policy.json").unlink()
    assert av("run", "branch-policy", "check", "r-1").exit_code == 15


def test_auto_stop_check_paths(repo, monkeypatch):
    pages = {
        None: {"points": [{"metrics": {"loss": 1.0}}, {"metrics": {"loss": 1.1}}], "next_cursor": "c2"},
        "c2": {"points": [{"metrics": {"loss": 1.2}}, {"metrics": {"loss": 1.3}}], "next_cursor": None},
    }
    fake = use(monkeypatch, {
        "/metrics": lambda p: Resp(200, pages[p.get("cursor")]),
        "/stop": Resp(200),
    })
    out = av("run", "auto-stop-check", "r-1", "--metric", "loss", "--patience", "3", "--stop")
    assert "auto-stop condition met: plateau (stopped)" in out.output
    assert any(url.endswith("/stop") for url, _ in fake.session.posts)
    quiet = av("run", "auto-stop-check", "r-1", "--metric", "loss", "--patience", "9")
    assert "No auto-stop condition met." in quiet.output
    use(monkeypatch, {"/metrics": Resp(404)})
    assert av("run", "auto-stop-check", "r-1", "--metric", "loss").exit_code == 15
    use(monkeypatch, {}, available=False)
    assert av("run", "auto-stop-check", "r-1", "--metric", "loss").exit_code == 13

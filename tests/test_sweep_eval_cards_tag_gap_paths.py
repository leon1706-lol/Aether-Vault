"""sweep/eval/tag CLI text-mode output and failure branches, and model/data card rendering."""
import json
import subprocess
import sys
import types

from av_cli import output
import pytest
from click.testing import CliRunner

from python.av_areas.runs.service import cards
from python.av_areas.evaluation.command import eval as cmd_eval
from python.av_cli import cmd_tag
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402
from av_engine import remote


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def write_spec(path, command='python -c "print(1)" {a}'):
    path.write_text(json.dumps({"params": {"a": [1, 2]}, "command": command, "metric": "m", "direction": "min"}))
    return str(path)


def test_sweep_cli_text_output(repo, monkeypatch):
    assert "No sweeps yet" in av("sweep", "list").output
    spec = write_spec(repo / "s.json")
    created = av("sweep", "create", "--name", "demo", "--spec", spec)
    assert "trial(s) (grid)" in created.output
    sweep_id = created.output.split()[1].rstrip(":")
    assert av("sweep", "create", "--name", "d", "--spec", spec, "--grid", "--random", "2").exit_code == 15
    bad = repo / "bad.json"
    bad.write_text("{}")
    assert av("sweep", "create", "--name", "x", "--spec", str(bad)).exit_code == 15
    assert av("sweep", "run", sweep_id, "--parallel", "many").exit_code == 2
    dry = av("sweep", "run", sweep_id, "--dry-run")
    assert "#0  " in dry.output
    assert sweep_id in av("sweep", "list").output
    import python.av_areas.runs.service.sweeps as sweeps

    outcome = {"sweep": sweep_id, "completed": 1, "failed": 1, "status": "partial", "best": {"index": 0, "params": {"a": 1}}}
    monkeypatch.setattr(sweeps, "run_sweep", lambda *a, **k: outcome)
    out = av("sweep", "run", sweep_id).output
    assert "1 completed, 1 failed" in out and "best trial #0" in out
    monkeypatch.setattr(sweeps, "run_sweep", lambda *a, **k: (_ for _ in ()).throw(sweeps.SweepError("bad run")))
    assert av("sweep", "run", sweep_id).exit_code == 15


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body or {}, text

    def json(self):
        return self._body


class Client:
    server_url = "http://reg"

    def __init__(self, routes, uploads=True):
        self.routes, self.uploads = routes, uploads
        self.session = types.SimpleNamespace(get=self.get, post=self.post)

    def server_available(self):
        return True

    def upload_object(self, path, object_id):
        return self.uploads

    def get(self, url, params=None):
        return self.routes.get(url.rsplit("/api/", 1)[1], Resp(404))

    def post(self, url, json=None):
        return self.routes.get(url.rsplit("/api/", 1)[1], Resp(404))


def use(monkeypatch, routes, uploads=True):
    fake = Client(routes, uploads)
    monkeypatch.setattr(remote, "registry", lambda root: fake)
    return fake


def test_eval_register_failures_and_text_output(repo, monkeypatch):
    suite = repo / "suite.json"
    suite.write_text("{broken")
    use(monkeypatch, {})
    assert "not valid JSON" in av("eval", "register", "s", str(suite)).output
    suite.write_text('{"cases": []}')
    use(monkeypatch, {}, uploads=False)
    assert av("eval", "register", "s", str(suite)).exit_code == 13
    use(monkeypatch, {"eval/suites": Resp(500, text="no")})
    assert "rejected" in av("eval", "register", "s", str(suite)).output
    use(monkeypatch, {"eval/suites": Resp(200, {"id": "abcdefghij"})})
    assert "registered (abcdefgh), blind" in av("eval", "register", "s", str(suite), "--blind").output


def test_eval_reveal_and_adapter_runs(repo, monkeypatch):
    use(monkeypatch, {"eval/results/5/reveal": Resp(403)})
    assert av("eval", "reveal", "5").exit_code == 20
    use(monkeypatch, {"eval/results/5/reveal": Resp(500, text="x")})
    assert av("eval", "reveal", "5").exit_code == 15
    use(monkeypatch, {"eval/results/5/reveal": Resp(200, {"score": 0.9})})
    assert "revealed: 0.9" in av("eval", "reveal", "5").output
    adapters = {"eval/adapters": Resp(200, {"adapters": [{"name": "a", "command": ["prog", "x"]}]})}
    use(monkeypatch, adapters)
    assert "a: prog x" in av("eval", "adapter", "list").output
    assert av("eval", "adapter", "run", "ghost").exit_code == 15
    real_run = subprocess.run

    def run(args, **kw):
        if args[0] == "prog":
            return replies.pop(0)
        return real_run(args, **kw)

    monkeypatch.setattr(cmd_eval.subprocess if hasattr(cmd_eval, "subprocess") else subprocess, "run", run)
    for reply, fragment in [(OSError("no prog"), "failed to run"),
                            (subprocess.CompletedProcess([], 0, "not json", ""), "valid JSON"),
                            (subprocess.CompletedProcess([], 0, '{"ok": 1}', ""), '"ok": 1')]:
        replies = [reply] if not isinstance(reply, BaseException) else []
        if isinstance(reply, BaseException):
            monkeypatch.setattr(subprocess, "run", lambda *a, _r=reply, **k: (_ for _ in ()).throw(_r))
        else:
            monkeypatch.setattr(subprocess, "run", lambda *a, _r=reply, **k: _r)
        assert fragment in av("eval", "adapter", "run", "a").output


def test_tag_signature_status_and_show_output(repo, monkeypatch):
    assert cmd_tag._signature_status(None) == "unsigned"
    import python.av_core.signing as signing

    class Unavailable(Exception):
        pass

    monkeypatch.setattr(signing, "SigningUnavailable", Unavailable)
    monkeypatch.setattr(signing, "verify_signature", lambda body: (_ for _ in ()).throw(Unavailable()))
    assert cmd_tag._signature_status({"signature": {}}) == "unverifiable"
    monkeypatch.setattr(signing, "verify_signature", lambda body: (False, "tampered"))
    assert cmd_tag._signature_status({"signature": {}}) == "invalid: tampered"
    monkeypatch.setattr(signing, "verify_signature", lambda body: (True, ""))
    assert cmd_tag._signature_status({"signature": {}}) == "verified"
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    assert av("commit", "-m", "c", "--no-upload").exit_code == 0
    assert av("tag", "v1", "-m", "release").exit_code == 0
    shown = av("tag", "show", "v1").output
    assert "Tagger:" in shown and "commit " in shown
    assert av("tag", "show", "nope").exit_code == 15
    assert json.loads(av("--output", "json", "tag", "delete", "v1").output)["data"]["target"]
    assert av("tag", "v2").exit_code == 0 and "Deleted tag v2" in av("tag", "delete", "v2").output


def test_cards_render_run_parents_unreadable_files_and_environment(repo, monkeypatch):
    commit = {"hash": "a" * 40, "message": "m", "timestamp": "t", "author": "me", "run_id": "r-1",
              "parents": ["b" * 40], "tags": ["x"], "metrics": {"loss": 1, "loss__unit": "nats"},
              "tree": {"m.safetensors": {"size": 2048}, "d.csv": {"size": 10}}}
    monkeypatch.setattr(cards, "_inspect_file", lambda root, rel, entry, temp: (
        {"error": "bad"} if rel.startswith("m") else {"format": "csv", "arrays": 2, "elements": 20, "rows": 10,
                                                      "dtypes": ["f8"], "shapes": {}}))
    patch_engine(monkeypatch, "load_env_snapshot", lambda root: ("s" * 20, {"python": "3.12", "platform": "x", "pins": {"numpy": "2"}}))
    patch_engine(monkeypatch, "capture_code_pointer", lambda root: {"git_sha": "c" * 40, "git_remote": "origin", "dirty": True})
    model, _ = cards.build_card(repo, "model", commit)
    assert "Run:" in model and "Parent:" in model and "unreadable (bad)" in model and "numpy 2" in model
    assert "uncommitted changes" in model and "| loss | 1 nats |" in model
    data, _ = cards.build_card(repo, "data", commit)
    assert "10 rows, 2 column(s)/array(s), 20 values" in data
    assert output.size_text(5 * 1024 ** 4).endswith("TB") and sys is not None


def test_inspecting_an_unreadable_file_returns_its_error(repo, tmp_path):
    out = cards._inspect_file(repo, "d.csv", {"hash": "0" * 64, "size": 1}, tmp_path / "t")
    assert "error" in out
    assert cards._inspect_file(repo, "x.txt", {}, tmp_path / "t") is None
    assert [output.size_text(n) for n in (5, 2048, 3 * 1024 ** 2, 5 * 1024 ** 4)] == ["5 B", "2.0 KB", "3.0 MB", "5.0 TB"]

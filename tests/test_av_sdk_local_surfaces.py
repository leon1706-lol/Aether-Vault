"""av_sdk.Repo local surfaces: run_finish, sweeps, cards, repro, quant, notes and handoff publishing."""
import json

import pytest
from click.testing import CliRunner

from av_sdk import Repo, SDKError
from python.av_cli.main import cli


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return Repo(str(tmp_path))


def test_run_finish_needs_an_active_run(repo):
    with pytest.raises(SDKError, match="No active run"):
        repo.run_finish()


def test_run_finish_reports_delivery(repo, monkeypatch):
    from av_areas.runs.service.runs import _state_path

    state = _state_path(repo.path)
    state.parent.mkdir(parents=True, exist_ok=True)

    class Session:
        def __init__(self, status):
            self.status = status
            self.urls = []

        def post(self, url, **kw):
            self.urls.append(url)
            return type("R", (), {"status_code": self.status})()

    class Client:
        server_url = "http://reg"

        def __init__(self, status):
            self.session = Session(status)

        def server_available(self):
            return True

    for failed, status, endpoint in ((False, 200, "complete"), (True, 500, "fail")):
        state.write_text(json.dumps({"run_id": "r9"}), encoding="utf-8")
        client = Client(status)
        monkeypatch.setattr("av_engine.remote.registry", lambda root, c=client: c)
        out = repo.run_finish(failed=failed, metrics={"a": 1})
        assert out["delivered_to_registry"] is (status == 200) and out["status"] == ("failed" if failed else "completed")
        assert client.session.urls[0].endswith(f"/api/runs/r9/{endpoint}") and not state.exists()
    state.write_text(json.dumps({"run_id": "r9"}), encoding="utf-8")
    monkeypatch.setattr("av_engine.remote.registry", lambda root: (_ for _ in ()).throw(RuntimeError("down")))
    assert repo.run_finish()["delivered_to_registry"] is False


def test_sweep_errors_become_sdk_errors(repo):
    with pytest.raises(SDKError):
        repo.sweep_create("s", {"not": "a spec"})
    with pytest.raises(SDKError):
        repo.sweep_run("missing-sweep")


def test_sweep_create_and_dry_run(repo):
    made = repo.sweep_create("grid", {"command": "echo {lr}", "params": {"lr": [1, 2]}, "metric": "loss"})
    assert made["trials"] == 2 and made["name"] == "grid"
    ran = repo.sweep_run(made["id"], dry_run=True)
    assert ran


def test_card_validates_kind_and_ref(repo):
    with pytest.raises(SDKError, match="kind must be"):
        repo.card("other")
    with pytest.raises(SDKError, match="unknown ref"):
        repo.card("model", "no-such-ref")


def test_card_written_and_committed(repo):
    (repo.path / "w.txt").write_text("weights", encoding="utf-8")
    repo.add("w.txt")
    repo.commit("first", no_upload=True)
    out = repo.card("data", "HEAD", out="cards/DATA.md", inspect=False)
    assert (repo.path / "cards" / "DATA.md").is_file() and "markdown" in out
    done = repo.card("model", "HEAD", commit=True, inspect=False)
    assert done["committed"] and (repo.path / "MODEL_CARD.md").is_file()


def test_repro_check_unknown_run_is_a_validation_error(repo):
    with pytest.raises(SDKError):
        repo.repro_check("no-such-run")


def test_quant_metrics_and_errors(repo):
    csv = repo.path / "ret.csv"
    csv.write_text("ret\n" + "\n".join(["0.01", "-0.005", "0.02", "0.0", "0.01"]) + "\n", encoding="utf-8")
    out = repo.quant_metrics(csv, returns_col="ret")
    assert "metrics" in out and out["freq"] == "daily"
    with pytest.raises(SDKError):
        repo.quant_metrics(csv, returns_col="nope")
    with pytest.raises(SDKError):
        repo.quant_backtest("no-such-dir")


def test_context_note_and_handoff_dict(repo, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "agent-x")
    note = repo.context_note("lr 1e-4 diverged")
    assert note["entry"]["agent"] == "agent-x"
    assert (repo.path / ".av" / "context" / "memory.jsonl").read_text(encoding="utf-8").count("diverged") == 1
    assert isinstance(repo.handoff_dict(), dict)


def test_handoff_dict_failure_is_reported(repo, monkeypatch):
    import av_engine.handoff as handoff

    monkeypatch.setattr(handoff, "validate_handoff", lambda doc: ["bad field"])
    with pytest.raises(SDKError, match="bad field"):
        repo.handoff_dict()


def test_publish_handoff_paths(repo, monkeypatch):
    monkeypatch.delenv("AV_RUN_ID", raising=False)
    monkeypatch.setattr(Repo, "_run_id", lambda self: None)
    with pytest.raises(SDKError, match="No active run"):
        repo.publish_handoff()
    monkeypatch.setattr(Repo, "_run_id", lambda self: "r1")

    class Client:
        server_url = "http://reg"

        def __init__(self, up=True, avail=True, status=200):
            self.up, self.avail, self.status = up, avail, status
            self.session = type("S", (), {"post": lambda s, url, **kw: type("R", (), {"status_code": status})()})()

        def server_available(self):
            return self.avail

        def upload_object(self, path, h):
            return self.up

    for client, message in ((Client(avail=False), "unreachable"), (Client(up=False), "Failed to upload"),
                            (Client(status=500), "HTTP 500")):
        monkeypatch.setattr(Repo, "_client", lambda self, remote=None, c=client: c)
        with pytest.raises(SDKError, match=message):
            repo.publish_handoff()
    monkeypatch.setattr(Repo, "_client", lambda self, remote=None: Client())
    out = repo.publish_handoff()
    assert out["run_id"] == "r1" and len(out["avh_object_id"]) == 64

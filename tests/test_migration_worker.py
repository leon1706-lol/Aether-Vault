# ruff: noqa: F811 -- pytest fixtures imported from other test modules
"""`av migrate worker`: a leased job is carried out by the real engine and reported, with the secret only in memory."""
from __future__ import annotations

import json
import subprocess
import threading

import pytest
import requests
from test_migration_center import batch, clock, job, lease  # noqa: F401
from test_migration_org import set_rules
from test_server import client, db  # noqa: F401

from python.av_cli.main import cli
from av_integrations.migration import engine, worker
from av_integrations.migration.state import MigrationError, State, known
from click.testing import CliRunner


class Registry:
    """The test server, as the worker's client sees it."""

    server_url = "http://testserver"

    def __init__(self, app):
        self.session = self
        self.app = app
        self.sent = []

    def post(self, url, json=None, timeout=None):
        self.sent.append((url.removeprefix(self.server_url), json))
        answer = self.app.post(url.removeprefix(self.server_url), json=json)
        answer.raise_for_status = lambda a=answer: _raise(a)
        return answer


def _raise(answer):
    if answer.status_code >= 400:
        raise requests.HTTPError(response=answer)


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture(autouse=True)
def local_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_MIGRATION_LOCAL_ROOTS", str(tmp_path))


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Bo")
    git(root, "config", "user.email", "bo@example.invalid")
    (root / "a.txt").write_bytes(b"one\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-qm", "one")
    return root


@pytest.fixture
def pushed(monkeypatch):
    """The worker's push goes to this list; the server's data plane has its own tests."""
    sent = []

    class Repo:
        def __init__(self, folder):
            self.folder = folder

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def push(self):
            sent.append(self.folder)
            return {"still_queued": []}

    monkeypatch.setattr("av_sdk.Repo", Repo)
    return sent


def test_an_approved_job_is_moved_then_kept_current(db, clock, source, tmp_path, pushed):
    from datetime import timedelta

    db.post("/api/migration/connections", json={"name": "git1", "kind": "git", "secret": "s3cret"})
    made = job(db, batch(db), source=str(source), connection="git1", repeat_minutes=60, plan={"adapter": "git"})
    registry, work, lines = Registry(db), tmp_path / "work", []
    assert worker.run(registry, work, "w1", once=True, say=lines.append) == 1
    shown = db.get(f"/api/migration/jobs/{made['id']}").json()
    assert shown["state"] == "finished" and shown["report"]["commits"] == 1, shown
    kept, = db.get("/api/migration/certificates").json()
    assert kept["result"] == "complete" and "certificate" not in shown["report"]
    folder = work / "proj-a"
    assert pushed == [folder] and known(folder) and "finished" in lines[-1]
    written = b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())
    assert b"s3cret" not in written and "s3cret" not in json.dumps(shown)

    source.joinpath("a.txt").write_bytes(b"two\n")
    git(source, "commit", "-qam", "two")
    clock["now"] += timedelta(minutes=61)
    assert worker.run(registry, work, "w2", once=True) == 1
    shown = db.get(f"/api/migration/jobs/{made['id']}").json()
    assert shown["state"] == "finished" and shown["report"]["changes"] >= 1 and shown["report"]["conflicts"] == 0
    assert len(known(folder)) == 1


def test_one_bad_job_is_reported_and_stays_alone(db, clock, tmp_path, source, pushed):
    batch_id = batch(db, max_parallel=4)
    bad = job(db, batch_id, source=str(tmp_path / "nothing"), plan={"adapter": "git"})
    good = job(db, batch_id, source=str(source), target_project="proj-b", plan={"adapter": "git"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 2
    states = {j["id"]: j for j in db.get("/api/migration/jobs").json()}
    assert states[bad["id"]]["state"] == "failed" and states[bad["id"]]["report"]["error"]
    assert states[good["id"]]["state"] == "finished"


def test_a_lost_lease_stops_the_work(db, clock, tmp_path, monkeypatch):
    made = job(db, batch(db))
    registry = Registry(db)
    held = worker.Job(registry, "w1", lease(db))
    held.progress(1, 2, "a")
    held.post("progress", {"progress": {}})
    stranger = worker.Job(registry, "w2", {"job": made})
    with pytest.raises(worker.Lost):
        stranger.post("progress", {"progress": {}})
    with pytest.raises(worker.Lost):
        stranger.progress(1, 2, "a")

    paused = []
    monkeypatch.setattr(worker, "_in_state", lambda folder, status: ["mig_x"])
    monkeypatch.setattr(engine, "pause", lambda folder, i: paused.append(i))
    stranger.seconds = 0
    stranger.beat(tmp_path)
    assert paused == ["mig_x"]

    calls = []

    def flaky(what, body):
        calls.append(what)
        if len(calls) > 1:
            held.finish()
        raise requests.ConnectionError("away")

    held.seconds, held.post = 0, flaky
    held.beat(tmp_path)
    assert len(calls) == 2


def test_a_job_taken_away_is_not_reported(db, clock, tmp_path, monkeypatch):
    job(db, batch(db))
    lines = []

    def lost(*args):
        raise worker.Lost("gone")

    monkeypatch.setattr(worker, "carry_out", lost)
    registry = Registry(db)
    turns = iter([False, True])
    assert worker.run(registry, tmp_path, "w1", stop=lambda: next(turns), say=lines.append) == 0
    assert lines[-1] == "gone" and not any(url.endswith("/report") for url, _ in registry.sent)

    monkeypatch.setattr(worker, "carry_out", lambda *a: ("finished", {}))
    clock["now"] += __import__("datetime").timedelta(hours=1)
    real = registry.post
    registry.post = lambda url, json=None, timeout=None: (_ for _ in ()).throw(worker.Lost("late")) \
        if url.endswith("/report") else real(url, json=json)
    turns = iter([False, True])
    assert worker.run(registry, tmp_path, "w1", stop=lambda: next(turns), say=lines.append) == 0
    assert lines[-1] == "late"


def test_with_nothing_to_do_it_waits(tmp_path):
    answers = []

    class Empty(Registry):
        def post(self, url, json=None, timeout=None):
            answers.append(url)

            class Answer:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"job": None}

            return Answer()

    turns = iter([False, False, True])
    assert worker.run(Empty(None), tmp_path, "w1", idle=0, stop=lambda: next(turns)) == 0
    assert len(answers) == 2


def test_the_command(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.delenv("AV_API_TOKEN", raising=False)
    args = ["migrate", "worker", "--server", "http://127.0.0.1:9", "--work", str(tmp_path), "--once"]
    assert runner.invoke(cli, args).exit_code == 12
    monkeypatch.setenv("AV_API_TOKEN", "t")
    seen = {}

    def fake(client_, work, name, *, once, say, region, isolate):
        assert (region, isolate) == ("", True)
        seen.update(name=name, once=once, url=client_.server_url)
        say("working")
        return 3

    monkeypatch.setattr(worker, "run", fake)
    said = runner.invoke(cli, [*args, "--name", "my box!"])
    assert said.exit_code == 0 and "3 job(s) done" in said.output and "working" in said.output, said.output
    assert seen == {"name": "my-box-", "once": True, "url": "http://127.0.0.1:9"}
    assert json.loads(runner.invoke(cli, ["--output", "json", *args]).output)["data"]["jobs"] == 3

    def refuse(*a, **k):
        response = type("R", (), {"status_code": 403})()
        raise requests.HTTPError(response=response)

    monkeypatch.setattr(worker, "run", refuse)
    assert "HTTP 403" in runner.invoke(cli, args).output
    for error, code in ((requests.ConnectionError(), 13), (KeyboardInterrupt(), 0)):
        def raising(*a, _error=error, **k):
            raise _error

        monkeypatch.setattr(worker, "run", raising)
        assert runner.invoke(cli, args).exit_code == code


def test_a_lent_sign_in_is_only_for_its_job():
    from av_plugin_sdk.context import Connection

    lent = Connection("only-here", "git", secret="x")
    with engine.lend(lent):
        assert engine.signed_in("only-here") is lent
        with pytest.raises(MigrationError):
            engine.signed_in("another")
    with pytest.raises(MigrationError):
        engine.signed_in("only-here")
    assert State and threading


def test_a_job_that_stops_for_a_secret_fails_and_another_source_is_moved_beside_it(db, clock, source, tmp_path, pushed):
    made = job(db, batch(db), source=str(source), plan={"adapter": "git"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    (source / "key.pem").write_bytes(b"-----BEGIN " + b"PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----\n")
    git(source, "add", "key.pem")
    git(source, "commit", "-qm", "oops")
    other = tmp_path / "other"
    other.mkdir()
    (other / "key.pem").write_bytes((source / "key.pem").read_bytes())
    second = job(db, batch(db), source=str(other), plan={"adapter": "folder"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    states = {j["id"]: j for j in db.get("/api/migration/jobs").json()}
    assert states[made["id"]]["state"] == "finished" and states[second["id"]]["state"] == "failed"
    assert states[second["id"]]["report"]["secrets"] == 1


def test_the_rules_are_held_against_what_the_source_really_holds(db, clock, source, tmp_path, pushed):
    set_rules(db, {"max_bytes": 2})
    made = job(db, batch(db), source=str(source), plan={"adapter": "git", "bytes": 1, "verify": "full"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    shown = db.get(f"/api/migration/jobs/{made['id']}").json()
    assert shown["state"] == "failed" and "at most 2 bytes" in shown["report"]["error"] and pushed == []


def test_a_saved_plan_keeps_its_choices_and_brings_its_members(db, clock, source, tmp_path, pushed):
    members = [{"user": "ada", "level": "owner"}]
    plan = {"adapter": {"name": "git", "version": "1"}, "options": {"mode": "snapshot"}, "permissions": members,
            "retention_days": 3}
    made = job(db, batch(db), source=str(source), plan=plan)
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    report = db.get(f"/api/migration/jobs/{made['id']}").json()["report"]
    assert report["platform"] == "git" and report["permissions"] == members and report["owner"] == "ada"
    project = tmp_path / "work" / "proj-a"
    assert json.loads((project / ".av" / "config").read_text(encoding="utf-8"))["migrate.retention_days"] == 3
    kept = State(project, known(project)[0]).plan()
    assert kept["options"]["mode"] == "snapshot"


def test_a_connection_may_not_point_at_the_workers_folders_either(db, clock, tmp_path, pushed, monkeypatch):
    monkeypatch.delenv("AV_MIGRATION_LOCAL_ROOTS")
    db.post("/api/migration/connections", json={"name": "local", "kind": "git", "url": str(tmp_path)})
    made = job(db, batch(db), connection="local", plan={"adapter": "git"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    report = db.get(f"/api/migration/jobs/{made['id']}").json()["report"]
    assert "AV_MIGRATION_LOCAL_ROOTS" in report["error"] and pushed == []


def test_twenty_mixed_projects_survive_a_worker_that_dies(db, clock, tmp_path, pushed, monkeypatch):
    from datetime import timedelta

    batch_id, made = batch(db, max_parallel=4), []
    for number in range(20):
        root = tmp_path / f"source-{number}"
        root.mkdir()
        (root / "data.txt").write_bytes(f"project {number}\n".encode())
        adapter = "git" if number % 2 else "folder"
        if number % 2:
            git(root, "init", "-q", "-b", "main")
            git(root, "add", "data.txt")
            git(root, "-c", "user.name=Bo", "-c", "user.email=bo@example.invalid", "commit", "-qm", "one")
        made.append(job(db, batch_id, source=str(root), target_project=f"proj-{number}", plan={"adapter": adapter}))
    finishing, finalise = [], engine._finalise

    def dies_in_the_eighth(*args):
        finishing.append(args)
        if len(finishing) == 8:
            raise KeyboardInterrupt  # the process ends: nothing is reported, the lease stays
        return finalise(*args)

    monkeypatch.setattr(engine, "_finalise", dies_in_the_eighth)
    registry, work = Registry(db), tmp_path / "work"
    with pytest.raises(KeyboardInterrupt):
        worker.run(registry, work, "w1", once=True)
    clock["now"] += timedelta(seconds=400)
    assert worker.run(registry, work, "w2", once=True) == 13
    shown = db.get("/api/migration/jobs").json()
    assert [j["state"] for j in shown] == ["finished"] * 20, shown
    for number in range(20):
        assert len(known(work / f"proj-{number}")) == 1


def test_a_connections_limits_reach_the_copy(db, clock, source, tmp_path, pushed, monkeypatch):
    from av_integrations.core import http

    seen, run = {}, engine.run

    def spy(*args, **options):
        seen.update(options, pace=http.PACE.rate)
        return run(*args, **options)

    monkeypatch.setattr(engine, "run", spy)
    monkeypatch.setattr(http, "PACE", None)
    limits = {"workers": 2, "max_rate": 10**9, "requests_per_second": 50}
    db.post("/api/migration/connections", json={"name": "git1", "kind": "git", "options": limits})
    job(db, batch(db), source=str(source), connection="git1", plan={"adapter": "git"})
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True) == 1
    assert seen["rate"] == 10**9 and seen["pace"] == 50 and 1 <= seen["workers"] <= 2


def test_each_job_has_a_process_of_its_own(tmp_path, monkeypatch):
    spec = {"id": "job-1", "source": "x", "target_project": "p", "plan": {}}
    sent = []

    class Registry:
        server_url = "http://127.0.0.1:9"

    held = worker.Job(Registry(), "w1", {"job": spec})
    monkeypatch.setattr(worker.Job, "post", lambda self, what, body: sent.append((what, body)))
    for code, outcome, why in ((0, "finished", ""), (3, "failed", ""),
                               (4, "lost", "the registry gave the job to another worker")):
        monkeypatch.setattr(worker.subprocess, "run", lambda command, code=code, **more: subprocess.CompletedProcess(command, code))
        assert worker._apart(held, {"job": spec}, tmp_path) == (outcome, why)
    assert sent == []  # a process that ended this way has told the registry itself
    monkeypatch.setattr(worker.subprocess, "run", lambda command, **more: subprocess.CompletedProcess(command, 139))
    assert worker._apart(held, {"job": spec}, tmp_path) == ("failed", "")
    assert "ended with code 139" in sent[0][1]["report"]["error"]


def test_the_job_process_starts_and_ends_without_a_report_when_it_cannot_reach_the_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_API_TOKEN", "t")
    spec = {"id": "job-1", "source": str(tmp_path / "nothing"), "target_project": "p", "plan": {"adapter": "git"}}
    asked = {"server": "http://127.0.0.1:9", "worker": "w1", "leased": {"job": spec}, "work": str(tmp_path / "work")}
    done = subprocess.run(worker.module_command(worker.__name__), input=json.dumps(asked).encode(), capture_output=True)
    assert done.returncode == 1 and b"127.0.0.1" in done.stderr


@pytest.mark.parametrize("outcome, refused, code", [("finished", False, 0), ("failed", False, 3),
                                                   ("finished", True, 4), ("lost", False, 4)])
def test_the_child_reports_and_says_how_it_ended(tmp_path, monkeypatch, outcome, refused, code):
    import io

    monkeypatch.setenv("AV_API_TOKEN", "t")
    spec = {"id": "job-1", "source": "x", "target_project": "p", "plan": {}}
    asked = {"server": "http://127.0.0.1:9", "worker": "w1", "leased": {"job": spec}, "work": str(tmp_path)}
    sent = []

    def carried(*args):
        if outcome == "lost":
            raise worker.Lost("taken away")
        return outcome, {"n": 1}

    def post(self, what, body):
        if refused:
            raise worker.Lost("taken away")
        sent.append(body)

    monkeypatch.setattr(worker, "carry_out", carried)
    monkeypatch.setattr(worker.Job, "post", post)
    monkeypatch.setattr(worker.sys, "stdin", io.StringIO(json.dumps(asked)))
    with pytest.raises(SystemExit) as ended:
        worker.child()
    assert ended.value.code == code
    assert sent == ([] if code == 4 else [{"outcome": outcome, "report": {"n": 1}}])

def test_a_worker_outside_the_allowed_regions_gets_no_job(db, clock, tmp_path, monkeypatch):
    from test_migration_org import set_rules

    job(db, batch(db), plan={"regions": {"source": "eu"}})
    set_rules(db, {"regions": ["eu"]})
    lines = []
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True, say=lines.append, region="us") == 0
    assert "(us) is not allowed" in lines[0]
    assert worker.run(Registry(db), tmp_path / "work", "w1", once=True, say=lines.append) == 0
    assert "unknown" in lines[1]
    monkeypatch.setenv("AV_REGION", "eu")
    assert db.get("/api/migration/dry-run").json()["refused"] == 0
    assert lease(db) == {"job": None, "refused": "this worker's region (unknown) is not allowed to hold the data"}
    assert db.post("/api/migration/lease", json={"worker": "w1", "region": "eu"}).json()["job"]

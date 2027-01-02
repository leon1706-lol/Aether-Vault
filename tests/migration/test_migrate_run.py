"""`av migrate` through the real command line, and the same from the SDK."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from av_cli import output
import pytest
from click.testing import CliRunner

from av_areas.integrations.command import migrate_run as cmd_migrate_run
from av_cli.main import cli
from av_integrations import adapters
from av_integrations.migration import engine, state
from av_plugin_sdk.errors import Damaged
from av_sdk import Migration

sys.path.append(str(Path(__file__).parent))
from fake_source import Fake, revision  # noqa: E402

TOKEN = b'token = "hf_' + b"a1B2c3D4" * 5 + b'"\n'


@pytest.fixture
def fake(monkeypatch):
    class Source(Fake):
        history = [revision("one", {"a.txt": b"alpha\n"}, refs=("heads/main",))]
        broken: dict = {}

        def detect(self, location):
            from av_plugin_sdk.types import Detection

            return Detection("fake", location) if location.startswith("fake://") else None

    monkeypatch.setitem(adapters.SOURCES, "fake", Source)
    order = {"fake": adapters.SOURCES.pop("fake"), **adapters.SOURCES}
    monkeypatch.setattr(adapters, "SOURCES", order)
    return Source


def av(*arguments, code=0, **options):
    result = CliRunner().invoke(cli, list(arguments), **options)
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def data(*arguments, code=0):
    return json.loads(av("--output", "json", *arguments, code=code).splitlines()[-1])


@pytest.fixture
def project(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "a.py").write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    return folder


def test_a_path_is_a_source(project, monkeypatch):
    assert "into " + str(project) in av("migrate", "./project", "--dry-run")
    assert not (project / ".av").exists()
    assert "approve the plan" in av("migrate", "project", code=15)
    said = av("migrate", "project", "--yes")
    assert "finalised" in said and "refs/heads/main" in said
    monkeypatch.chdir(project)
    identifier = state.known(project)[0]
    assert identifier in av("migrate", "status") and identifier in av("migrate", "history")
    assert av("migrate", "report", identifier).startswith(f"# Migration {identifier}")
    assert "<!doctype html>" in av("migrate", "report", identifier, "--format", "html")
    assert data("migrate", "report", identifier)["data"]["counts"]["preserved"] == 1
    assert json.loads(av("migrate", "report", identifier, "--format", "json"))["id"] == identifier
    assert "as at the source" in av("migrate", "verify", identifier, "--against-source")
    assert data("migrate", "verify", identifier)["data"]["checked"] == 1
    (project / "a.py").write_text("changed\n")
    assert data("migrate", "verify", identifier, code=26)["error"]["code"] == "integrity_failed"
    assert "another plan today" not in av("migrate", "verify", identifier, code=26)
    assert "give a MIGRATION_ID" in av("migrate", "verify", code=2)
    assert "confirm with --yes" in av("migrate", "rollback", identifier, code=15)
    assert "rolled back" in av("migrate", "rollback", identifier, "--yes")
    assert "only a finished one" in av("migrate", "verify", identifier, code=15)
    assert "No migration here yet" not in av("migrate", "status", identifier)
    assert "no migration mig_00000000" in av("migrate", "status", "mig_00000000", code=15)


def test_nothing_there_yet(project, monkeypatch, tmp_path):
    assert "not an Aether-Vault repository" in av("migrate", "status", "--into", str(project), code=10)
    monkeypatch.chdir(project)
    av("init")
    assert "No migration here yet" in av("migrate", "status")
    assert "No migration here yet" in av("migrate", "history")
    assert "none is unfinished" in av("migrate", "resume", code=15)


def test_sources_discover_and_inspect(project, fake):
    assert "mlflow" in av("migrate", "sources")
    assert "No other tool's data" in av("migrate", "discover", str(project))
    (project / "run").mkdir()
    (project / "run" / "events.out.tfevents.1.host").write_bytes(b"x")
    found = data("migrate", "discover", str(project))["data"]["found"]
    assert [f["source"] for f in found] == ["tensorboard"] * len(found) and found
    assert "revisions" in av("migrate", "inspect", str(project))
    assert data("migrate", "inspect", "fake://x", "--from", "fake")["data"]["platform"] == "fake"
    assert "fake at fake://x" in av("migrate", "inspect", "fake://x")
    from av_plugin_sdk.types import Inspection

    fake.inspect = lambda self, location, scope: Inspection("fake", location, "1", refs=("heads/main",))
    assert "  heads/main" in av("migrate", "inspect", "fake://x")
    assert "no source recognises" in av("migrate", "inspect", "nothing-here", code=15)


def test_plan_files(project, fake, tmp_path):
    out = tmp_path / "plan.json"
    fake.history = [revision("one", {"a.txt": b"alpha\n"})]
    assert "branches and tags" not in av("migrate", "plan", "fake://x")
    fake.history = [revision("one", {"a.txt": b"alpha\n"}, refs=("heads/main",))]
    assert "written to" in av("migrate", "plan", "fake://x", "-o", str(out))
    assert "Plan mig_" in av("migrate", "plan", "show", str(out))
    assert "is valid" in av("migrate", "plan", "validate", str(out))
    assert "into" in av("migrate", "run", str(out), "--dry-run", "--into", str(project))
    assert "approve the plan" in av("migrate", "run", str(out), "--into", str(project), code=15)
    said = data("migrate", "run", str(out), "--yes", "--into", str(project), "--progress")
    assert said["ok"] and said["data"]["state"] == "finalised"
    edited = json.loads(out.read_text())
    edited["bytes"] += 1
    out.write_text(json.dumps(edited))
    assert "changed after it was made" in av("migrate", "plan", "validate", str(out), code=15)
    identifier = state.known(project)[0]
    assert identifier in av("migrate", "plan", "show", identifier, "--into", str(project))


def test_stopped_and_continued(project, fake, monkeypatch):
    monkeypatch.chdir(project)
    fake.broken = {"a.txt": Damaged("cut off")}
    answer = data("migrate", "from", "fake", "fake://x", "--yes", code=30)
    assert answer["error"]["code"] == "migration_incomplete" and answer["error"]["data"]["counts"]["failed"] == 1
    identifier = state.known(project)[0]
    assert identifier in av("migrate", "run", "--dry-run")
    assert "1 files failed" in av("migrate", "resume", code=30)
    fake.broken = {}
    assert "finalised" in av("migrate", "run", identifier)


def test_cancel_and_pause(project, fake, monkeypatch):
    monkeypatch.chdir(project)
    fake.broken = {"a.txt": Damaged("cut off")}
    av("migrate", "from", "fake", "fake://x", "--yes", code=30)
    identifier = state.known(project)[0]
    assert "not running" in av("migrate", "pause", identifier, code=15)
    monkeypatch.setattr(engine, "pause", lambda root, i: None)
    assert "will pause" in av("migrate", "pause", identifier)
    assert "was removed" in av("migrate", "cancel", identifier)
    fake.broken = {}
    monkeypatch.setattr(engine, "run", lambda *a, **k: {"state": "paused", "secrets": [], "counts": {}})
    assert "paused; `av migrate resume" in av("migrate", "from", "fake", "fake://y", "--yes", code=30)


class Terminal:
    """CliRunner replaces stdin, so the question itself is answered."""

    @staticmethod
    def use(monkeypatch):
        monkeypatch.setattr(cmd_migrate_run, "_at_terminal", lambda: True)


def test_asks_at_a_terminal(project, fake, monkeypatch):
    monkeypatch.chdir(project)
    fake.history = [revision("one", {"c.py": TOKEN}, refs=("heads/main",))]
    Terminal.use(monkeypatch)
    answers = iter([False, True, "stop", "redact"])
    monkeypatch.setattr(cmd_migrate_run.click, "confirm", lambda *a, **k: next(answers))
    monkeypatch.setattr(cmd_migrate_run.click, "prompt", lambda *a, **k: next(answers))
    assert "Nothing was changed" in av("migrate", "from", "fake", "fake://x")
    said = av("migrate", "from", "fake", "fake://x", code=30)
    assert "c.py line 1: hugging face token" in said and "nothing was moved" in said
    assert "finalised" in av("migrate", "resume")


def test_approving_a_plan_file_at_a_terminal(project, fake, monkeypatch, tmp_path):
    out = tmp_path / "plan.json"
    av("migrate", "plan", "fake://x", "-o", str(out))
    Terminal.use(monkeypatch)
    answers = iter([False, True, False, True])
    monkeypatch.setattr(cmd_migrate_run.click, "confirm", lambda *a, **k: next(answers))
    assert "Nothing was changed" in av("migrate", "run", str(out), "--into", str(project))
    assert "finalised" in av("migrate", "run", str(out), "--into", str(project))
    identifier = state.known(project)[0]
    assert "confirm with --yes" in av("migrate", "rollback", identifier, "--into", str(project), code=15)
    assert "rolled back" in av("migrate", "rollback", identifier, "--into", str(project))


def test_push_after(project, monkeypatch):
    answers = iter([{"still_queued": []}, {"still_queued": ["x"]}])
    monkeypatch.setattr("av_engine.sync.push_queued", lambda *a, **k: next(answers))
    assert "sent to the registry" in av("migrate", "project", "--yes", "--push")
    (project / "b.py").write_text("y = 2\n")
    assert "queued for `av push`" in av("migrate", "project", "--yes", "--push")


def test_errors_keep_one_envelope(project, fake, monkeypatch):
    for error in (OSError("disk"), ValueError("odd")):
        monkeypatch.setattr(engine, "make_plan", lambda *a, e=error, **k: (_ for _ in ()).throw(e))
        assert data("migrate", "plan", "fake://x", code=15)["error"]["message"] in ("disk", "odd")


def test_progress_lines(capsys, monkeypatch):
    assert cmd_migrate_run._at_terminal() in (True, False)
    monkeypatch.setattr(cmd_migrate_run, "_json", lambda: True)
    report = cmd_migrate_run._progress(True)
    report(1, 2, "")
    report(1, 2, "")
    cmd_migrate_run._progress(False)(1, 1, "")
    assert capsys.readouterr().out.splitlines() == ['{"progress": {"bytes": 1, "total": 2}}']
    monkeypatch.setattr(cmd_migrate_run, "_json", lambda: False)
    monkeypatch.setattr(cmd_migrate_run.sys, "stderr", type("E", (), {
        "isatty": staticmethod(lambda: True), "write": lambda self, t: None, "flush": lambda self: None})())
    cmd_migrate_run._progress(False)(0, 0, "")
    assert output.size_text(5) == "5 B" and output.size_text(2 * 1024 ** 2) == "2.0 MB"


def test_from_python(project):
    migration = Migration.from_path(project)
    planned = migration.plan()
    assert "folder at" in planned.summary()
    assert migration.run().report()["state"] == "finalised"
    assert migration.certificate()["body"]["verification"]["done"] == 1
    assert migration.verify()["problems"] == []
    assert migration.rollback()["state"] == "rolled_back"


def test_from_python_with_a_named_source(project, fake):
    migration = Migration.from_source("fake", "fake://x", into=project)
    migration.run(verify=False, preserve_history=False)
    assert migration.report()["checked"] is False
    second = Migration.from_source("fake", "fake://x", into=project)
    with pytest.raises(state.MigrationError):
        second.run(plan=migration.plan(verify="none", mode="snapshot"))
    assert Migration("fake://x", "fake", into=project).into == project
    other = Migration("fake://x", "fake")
    other.id = state.known(project)[0]
    (project / ".av" / "migrations" / other.id / "certificate.json").unlink()
    other.into = project
    assert other.certificate() is None
    import av_sdk

    with pytest.raises(AttributeError):
        av_sdk.Nothing  # noqa: B018


def test_referenced_then_hydrated(project, fake, monkeypatch):
    monkeypatch.chdir(project)
    said = data("migrate", "from", "fake", "fake://x", "--yes", "--reference")
    assert said["data"]["counts"]["referenced"] == 1
    assert "Nothing to fetch" in av("migrate", "hydrate")
    identifier = state.known(project)[0]
    reference = {"migration": identifier, "revision": "one", "path": "a.txt"}
    (project / "a.txt.avref.json").write_text(json.dumps(reference))
    (project / "a.txt").unlink(missing_ok=True)
    assert "a.txt" in av("migrate", "hydrate")
    (project / "b.avref.json").write_text(json.dumps({**reference, "path": "b"}))
    assert data("migrate", "hydrate", code=30)["error"]["code"] == "migration_incomplete"


@pytest.mark.parametrize("choice", ["stop", "exclude", "redact"])
def test_a_found_secret_stays_nowhere_in_the_repository(project, choice):
    """Neither the downloaded copy nor the records may keep it (the source still does)."""
    secret = "AKIA" + "Q7" * 8
    (project / "keys.txt").write_text(f"one\n{secret}\n")
    into = project.parent / "moved"
    av("migrate", str(project), "--into", str(into), "--yes", *([] if choice == "stop" else ["--on-secret", choice]),
       code=30 if choice == "stop" else 0)
    held = [p for p in (into / ".av").rglob("*") if p.is_file() and secret.encode() in p.read_bytes()]
    assert held == []


def test_a_preview_mounts_the_result_and_moves_nothing(tmp_path, monkeypatch):
    from av_cli import driver_frame

    source, into = tmp_path / "source", tmp_path / "into"
    source.mkdir()
    (source / "a.txt").write_text("a\n")
    mounted = []

    class Api:
        def mount(self, path, root, **options):
            mounted.append((path, root, options))
            return {}

    monkeypatch.setattr(driver_frame, "require_driver", Api)
    command = ["--output", "json", "migrate", "from", "folder", str(source), "--into", str(into), "--yes",
               "--preview", str(tmp_path / "look")]
    shown = CliRunner().invoke(cli, command)
    assert shown.exit_code == 0, shown.output
    data = json.loads(shown.output)["data"]
    [(path, root, options)] = mounted
    assert path == str(tmp_path / "look") and root == options["repo"] == str(into) and options["mode"] == "read-only"
    assert options["ref"] == data["waiting"][0][2] and data["state"] == "paused"
    main = into / ".av" / "refs" / "heads" / "main"
    assert not main.is_file() or not main.read_text().strip()
    resumed = CliRunner().invoke(cli, ["migrate", "resume", data["id"], "--into", str(into)])
    assert resumed.exit_code == 0, resumed.output
    assert main.read_text().strip() == options["ref"]


def test_projects_that_need_each_other_are_named(tmp_path, monkeypatch):
    from av_integrations.migration import dependencies

    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "a.txt").write_text(name)
    monkeypatch.setattr(dependencies, "arrange", lambda folders: (list(folders), list(folders)))
    said = av("migrate", str(tmp_path / "one"), str(tmp_path / "two"), "--dry-run")
    assert "need each other in a circle" in said

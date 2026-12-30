"""One move for a project with Git and trackers: each run lands beside the history and is linked to the commit it names."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.adapters import project
from av_integrations.migration import engine, plan, report

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402

av, git, no_real_registry = test_export.av, test_export.git, test_export.no_real_registry
pytestmark = test_export.pytestmark


@pytest.fixture
def old(tmp_path):
    mlflow = pytest.importorskip("mlflow")
    root = tmp_path / "old"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid"), ("core.autocrlf", "false")):
        git(root, "config", key, value)
    (root / "train.py").write_bytes(b"print(1)\n")
    (root / ".gitignore").write_bytes(b"mlflow.db\nmlartifacts/\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "train")
    head = git(root, "rev-parse", "HEAD").strip()
    client = mlflow.tracking.MlflowClient(f"sqlite:///{(root / 'mlflow.db').as_posix()}")
    experiment = client.create_experiment("vision", artifact_location=(root / "mlartifacts").as_uri())
    (tmp_path / "model.bin").write_bytes(b"weights")
    for name, commit in (("named", head), ("unnamed", ""), ("elsewhere", "f" * 40)):
        run = client.create_run(experiment, tags={"mlflow.runName": name,
                                                  **({"mlflow.source.git.commit": commit} if commit else {})})
        client.log_metric(run.info.run_id, "loss", 0.5)
        if name == "named":
            client.log_artifact(run.info.run_id, str(tmp_path / "model.bin"))
        client.set_terminated(run.info.run_id)
    return root


def test_one_plan_holds_both_and_only_a_named_commit_makes_a_link(old, tmp_path, monkeypatch):
    name, found = adapters.detect(str(old))
    assert name == "project" and found.details["systems"] == ["git", "mlflow"]
    new = tmp_path / "new"
    new.mkdir()
    monkeypatch.chdir(new)
    av("init", "--yes", "--no-repl", "--mode", "local")
    made = engine.make_plan(str(old), "", plan.options())
    assert made["adapter"]["name"] == "project" and made["revisions"] == 4
    engine.prepare(new, made)
    done = engine.run(new, made["id"])
    assert done["state"] == "finalised", done["open"]
    [link] = done["links"]["runs"]
    assert link["source_commit"] == git(old, "rev-parse", "HEAD").strip() and link["of"] and link["commit"]
    assert done["links"]["unlinked_runs"] == 2 and done["meaning"]["problems"] == []
    assert "linked to the commit" in report.markdown(done)
    branches = sorted(p.name for p in (new / ".av" / "refs" / "heads").iterdir())
    assert branches == ["av-imports", "imported-mlflow-vision", "main"]
    assert engine.verify(new, made["id"], against_source=True)["problems"] == []


def test_a_project_of_one_system_is_left_to_its_own_adapter(tmp_path):
    alone = tmp_path / "alone"
    alone.mkdir()
    git(alone, "init", "-q")
    assert adapters.detect(str(alone))[0] == "git"
    assert project.systems(str(tmp_path / "nothing")) == ("", [])
    with pytest.raises(project.NotFound):
        adapters.create("project").inspect(str(tmp_path / "nothing"), plan.scope(plan.options()))


def test_a_tracker_that_cannot_be_read_is_passed_over_and_a_listing_can_be_resumed(old, monkeypatch):
    scope = plan.scope(plan.options())
    source = adapters.create("project")
    source.inspect(str(old), scope)
    everything = [r.id for r in source.revisions(scope)]
    assert [r.id for r in source.revisions(scope, after=everything[0])] == everything[1:]
    assert len(list(source.revisions(scope, after="unknown"))) == len(everything)
    source.close()

    def broken(self, location):
        raise project.PluginError("damaged")

    monkeypatch.setattr(project.TRACKERS["mlflow"][0], "detect", broken)
    assert project.systems(str(old)) == ("git", [])


def test_only_so_many_dvc_files_are_read(tmp_path, monkeypatch):
    from av_integrations.migration import dependencies

    for name in ("a.dvc", "b.dvc"):
        (tmp_path / name).write_text("outs: []\n")
    monkeypatch.setattr(dependencies, "_MOST_FILES", 1)
    assert [p.name for p in dependencies._dvc_files(tmp_path)] == ["a.dvc"]

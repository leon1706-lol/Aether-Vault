"""`plan show --tree/--graph/--conflicts/--impact` and `report --explain/--compare`."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_integrations.migration import engine, explain, plan, state

sys.path.append(str(Path(__file__).parent))
import test_engine  # noqa: E402
from fake_source import revision  # noqa: E402

from av_plugin_sdk.errors import AuthError, Damaged, NotFound  # noqa: E402

AT, fake = test_engine.AT, test_engine.fake


def invoke(*args: str) -> str:
    result = CliRunner().invoke(cli, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def test_views_of_a_plan_and_of_a_finished_run(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    into = tmp_path / "into"
    into.mkdir()
    made = engine.make_plan(AT, "fake", plan.options())
    engine.prepare(into, made)
    assert explain.tree(made, deepest=1) == {
        "heads/main": {"a.txt": 1, "d/": 1}, "heads/side": {"a.txt": 1, "old": 1}, "tags/v 1": {"a.txt": 1, "d/": 1}}
    drawn = explain.graph(made)
    assert drawn.startswith("graph TD") and "r0 --> r1" in drawn and "heads/main" in drawn
    renamed = [c for c in explain.conflicts(into, made) if c["kind"] == "name"]
    assert renamed == [{"kind": "name", "name": "tags/v 1", "source": "tags/v 1", "reason": renamed[0]["reason"]}]
    engine.run(into, made["id"])
    assert any(c["kind"] == "exists" for c in explain.conflicts(into, made))
    assert explain.conflicts(tmp_path / "no-repo", {**made, "refs": [], "warnings": [
        {"code": "path", "message": "odd name", "item": "x"}], "left_out": [{"path": "aux", "reason": "Windows"}]}) == [
        {"kind": "left out", "name": "aux", "reason": "Windows"}, {"kind": "path", "name": "x", "reason": "odd name"}]

    done = state.State(into, made["id"])
    history = explain.why(done, "a.txt")
    assert [h["state"] for h in history] == ["preserved", "preserved"] and history[0]["commit"]
    with pytest.raises(state.MigrationError, match="no file named"):
        explain.why(done, "absent")
    sides = explain.compare(done)
    assert sides["revisions"] == {"source": 2, "result": 2} and sides["not_copied"] == []
    assert "tags/v 1" in sides["renamed"]

    out = invoke("migrate", "plan", "show", made["id"], "--into", str(into), "--tree", "--graph", "--conflicts",
                 "--impact")
    assert "heads/main:" in out and "graph TD" in out and "name: tags/v 1" in out and "no file here" in out
    shown = json.loads(invoke("--output", "json", "migrate", "plan", "show", made["id"], "--into", str(into),
                              "--tree"))
    assert "heads/main" in shown["data"]["tree"]
    assert "preserved - copied byte for byte" in invoke("migrate", "report", made["id"], "--into", str(into),
                                                        "--explain", "a.txt")
    compared = invoke("migrate", "report", made["id"], "--into", str(into), "--compare")
    assert "revisions" in compared and "renamed: tags/v 1" in compared
    # the desktop's plan tabs ask for everything with the dry run; the status says how far a run is
    files = tmp_path / "files"
    files.mkdir()
    (files / "a.txt").write_text("a")
    asked = json.loads(invoke("--output", "json", "migrate", "guided", str(files), "--into", str(into), "--dry-run", "--views"))
    assert set(asked["data"]["views"]) == {"tree", "graph", "dependencies", "conflicts", "impact"}
    rows = json.loads(invoke("--output", "json", "migrate", "status", "--into", str(into)))["data"]["migrations"]
    assert rows[0]["done"] == rows[0]["revisions"] == 2 and rows[0]["failed"] == 0

    empty = tmp_path / "empty"
    (empty / ".av").mkdir(parents=True)
    assert explain.conflicts(empty, {**made, "warnings": [], "left_out": [], "refs": []}) == []


def test_what_still_names_the_old_tool(tmp_path):
    (tmp_path / ".dvc").mkdir()
    (tmp_path / ".dvc" / "config").write_text("[remote]\n  url = s3://b\n")
    (tmp_path / "train.py").write_text("import os\nimport wandb\n")
    (tmp_path / "requirements.txt").write_text("numpy\nmlflow==3\n")
    (tmp_path / "other.py").write_text("print('mlflow')\n")
    (tmp_path / "folder.py").mkdir()
    assert explain.impact(tmp_path) == [{"file": ".dvc/config", "lines": [2]}, {"file": "train.py", "lines": [2]},
                                        {"file": "requirements.txt", "lines": [2]}]
    out = CliRunner().invoke(cli, ["migrate", "plan", "show", "nothing"], catch_exceptions=False)
    assert out.exit_code != 0


def test_what_was_only_referenced_is_asked_again(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    into = tmp_path / "into"
    into.mkdir()
    made = engine.make_plan(AT, "fake", plan.options(mode="reference"))
    engine.prepare(into, made)
    engine.run(into, made["id"])
    total = engine.references(into, made["id"])
    assert total["total"] == total["available"] > 0 and total["missing"] == []
    assert "still at the old place" in invoke("migrate", "verify", made["id"], "--references", "--repo", str(into))
    shown = json.loads(invoke("--output", "json", "migrate", "verify", made["id"], "--references", "--repo", str(into)))
    assert shown["data"]["missing"] == []
    for error, why in ((AuthError("denied"), "no permission"), (NotFound("deleted"), "gone"),
                       (OSError("offline"), "not available now")):
        fake.broken = {"a.txt": error}
        assert {m["why"] for m in engine.references(into, made["id"])["missing"]} == {why}
    fake.broken = {}
    fake.history = [revision("one", {}), revision("two", {}, parents=("one",))]
    assert {m["why"] for m in engine.references(into, made["id"])["missing"]} == {"gone"}
    lost = CliRunner().invoke(cli, ["migrate", "verify", made["id"], "--references", "--repo", str(into)])
    assert lost.exit_code == 26 and "cannot be had" in lost.output
    assert CliRunner().invoke(cli, ["migrate", "verify", "mig_00000000", "--references", "--repo", str(into)]).exit_code == 15


def test_a_support_bundle_replaces_the_names(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    into = tmp_path / "into"
    into.mkdir()
    made = engine.make_plan(AT, "fake", plan.options(select=("a*", "d/*")))
    engine.prepare(into, made)
    fake.broken = {"a.txt": Damaged("a.txt of fake://somewhere is cut off, mail ada@example.org")}
    engine.run(into, made["id"])
    found = explain.diagnostics(state.State(into, made["id"]))
    text = json.dumps(found)
    assert found["failed"] and "a.txt" not in text and "somewhere" not in text and "ada@example.org" not in text
    assert found["plan"]["options"]["select"] == 2 and found["log"]
    monkeypatch.chdir(into)
    out = tmp_path / "bundle"
    invoke("support-bundle", str(out), "--migration", made["id"])
    assert json.loads((out / "bundle.json").read_text())["migration"]["id"] == made["id"]
    bad = CliRunner().invoke(cli, ["support-bundle", str(out), "--migration", "mig_00000000"])
    assert bad.exit_code == 15


def test_what_a_project_holds_and_needs(tmp_path):
    from av_integrations.migration import dependencies

    base, app, lone = tmp_path / "base", tmp_path / "app", tmp_path / "lone"
    for folder in (base / ".git", app / ".dvc", lone / "data", app / ".github" / "workflows"):
        folder.mkdir(parents=True)
    (base / ".git" / "config").write_text('[remote "origin"]\n\turl = https://u:secret@host.example/org/base.git\n')
    (app / ".gitmodules").write_text('[submodule "b"]\n\tpath = b\n\turl = https://host.example/org/base\n')
    (app / ".dvc" / "config").write_text("[core]\n    remote = s\n['remote \"s\"']\n    url = s3://bucket/x\n")
    (app / ".lfsconfig").write_text("not ini at all [")
    (app / "d.csv.dvc").write_text("outs:\n- path: d.csv\n")
    (app / "i.dvc").write_text("deps:\n- path: x\n  repo:\n    url: ../base\nouts:\n- path: x\n")
    (app / "bad.dvc").write_text("a: [")
    (app / "dvc.yaml").write_text("stages:\n  train:\n    cmd: x\n")
    (app / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    (app / ".gitlab-ci.yml").write_text("job: {}\n")

    found = dependencies.graph(app, "app", ["model.safetensors", "rows.parquet", "a.py"], ["run-1"])
    kinds = {(n["kind"], n["name"]) for n in found["nodes"]}
    assert {("model", "model.safetensors"), ("dataset", "rows.parquet"), ("dataset", "d.csv"), ("pipeline", "train"),
            ("pipeline", ".gitlab-ci.yml"), ("run", "run-1"), ("dvc remote", "s3://bucket/x"),
            ("data from another project", "../base")} <= kinds
    assert len(found["edges"]) == len(found["nodes"]) - 1 and found["mermaid"].startswith("graph LR")
    assert dependencies.arrange([app, lone, base]) == ([lone, base, app], [])
    (base / ".gitmodules").write_text(f'[submodule "a"]\n\turl = {app.as_posix()}\n')
    assert dependencies.arrange([app, lone, base]) == ([lone, app, base], [app, base])
    assert "secret" not in str(found)

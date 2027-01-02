"""`av migrate suggest`: only known patterns change, the result still parses, and one commit that can be undone."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from av_engine import editions
from av_integrations.migration import suggest
from av_integrations.migration.state import MigrationError

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402

av, git, no_real_registry = test_export.av, test_export.git, test_export.no_real_registry
pytestmark = test_export.pytestmark

TRAIN = '''import mlflow
import wandb
from transformers import Trainer
from lightning import Trainer as L

with mlflow.start_run() as run:
    trainer = Trainer(model=m, args=a)
    wandb.init(project="p")
    other = Trainer(model, args)
    empty = Trainer()
    mine = Trainer(model=m, callbacks=[x])
    model.save_pretrained("out")
with mlflow.start_run(): pass
'''
CI = "steps:\n  - run: dvc pull\n  - run: |\n      git lfs pull # data\n  - run: cd x && dvc pull\n"


def test_tracker_calls_and_trainers_get_the_lines_and_the_result_parses():
    changed, notes = suggest.python_file("train.py", TRAIN, lite=False)
    ast.parse(changed)
    assert "from av_plugins.trackers import link_run\n" in changed
    assert "from av_plugins.transformers import AetherVaultTrainerCallback\n" in changed
    assert "with mlflow.start_run() as run:\n    link_run()\n" in changed
    assert 'wandb.init(project="p")\n    link_run()\n' in changed
    assert "Trainer(callbacks=[AetherVaultTrainerCallback()], model=m, args=a)" in changed
    assert "empty = Trainer(callbacks=[AetherVaultTrainerCallback()])" in changed
    assert "other = Trainer(model, args)" in changed and "callbacks=[x]" in changed
    text = "\n".join(notes)
    assert "one-line `with`" in text and "saves a checkpoint" in text and text.count("add AetherVault") == 2
    assert suggest.python_file("train.py", changed, lite=False) == (changed, [])
    same, notes = suggest.python_file("train.py", TRAIN, lite=True)
    assert same == TRAIN and "need AV Main" in notes[-1]
    assert suggest.python_file("x.py", "def (", lite=False) == ("def (", [])


def test_a_last_line_without_newline_and_windows_line_ends_stay_valid():
    for text in ("import mlflow\nmlflow.start_run()", "import mlflow\r\nmlflow.start_run()\r\n"):
        changed, _ = suggest.python_file("t.py", text, lite=False)
        ast.parse(changed)
        assert "link_run()" in changed
    assert "\n" not in changed.replace("\r\n", "")


def test_a_change_that_would_not_parse_is_left_to_the_author(monkeypatch):
    real = ast.parse
    monkeypatch.setattr(suggest.ast, "parse", lambda t, *a, **k: (_ for _ in ()).throw(SyntaxError())
                        if "av_plugins" in t else real(t, *a, **k))
    changed, notes = suggest.python_file("t.py", "import mlflow\nmlflow.start_run()\n", lite=False)
    assert changed == "import mlflow\nmlflow.start_run()\n" and "by hand" in notes[-1]


def test_ci_and_workflow_files_become_recipes():
    changed, notes = suggest.ci_file("ci.yml", CI)
    assert changed.count("av pull") == 2 and "av pull # data" in changed and len(notes) == 1
    lines, notes = suggest.dvc_pipeline({"stages": {
        "train": {"cmd": "python t.py", "outs": ["model.pt", {"plots": {"cache": False}}]},
        "many": {"cmd": "python ${x}"}, "bad": None}})
    assert lines == ['av repro capture --run "train" --cmd "python t.py" --outputs "model.pt" --outputs "plots"']
    assert len(notes) == 2
    lines, notes = suggest.mlproject({"entry_points": {
        "main": {"command": "python t.py --lr {lr}", "parameters": {"lr": {"default": 0.1}}},
        "other": {"command": "python t.py {n}", "parameters": {"n": "int"}}, "none": None}})
    assert lines == ['av repro capture --run "main" --cmd "python t.py --lr 0.1"'] and len(notes) == 2
    sweep = {"program": "t.py", "metric": {"name": "acc", "goal": "maximize"}, "parameters": {
        "lr": {"min": 0.1, "max": 1.0, "distribution": "log_uniform_values"}, "b": {"values": [1]}, "c": {"value": 2}}}
    spec, why = suggest.wandb_sweep("s.yaml", sweep)
    assert not why and spec["direction"] == "max" and spec["params"]["lr"]["log"]
    assert spec["command"] == "python t.py --lr={lr} --b={b} --c={c}"
    assert "has no equal" in suggest.wandb_sweep("s", {"parameters": {"x": {"distribution": "normal"}}})[1]
    assert "program" in suggest.wandb_sweep("s", {"parameters": {"x": {"value": 1}}})[1]
    assert "metric" in suggest.wandb_sweep("s", {"program": "t.py", "parameters": {"x": {"value": 1}}})[1]


def write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode())


def test_the_patch_is_written_applied_as_one_commit_and_reverted(tmp_path, monkeypatch):
    old = tmp_path / "p"
    old.mkdir()
    git(old, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid"), ("core.autocrlf", "false")):
        git(old, "config", key, value)
    write(old, "train.py", "import mlflow\nmlflow.start_run()\n")
    write(old, ".github/workflows/ci.yml", CI)
    write(old, ".gitattributes", "*.psd filter=lfs diff=lfs\n")
    write(old, "dvc.yaml", "stages:\n  train:\n    cmd: python train.py\n")
    write(old, "sweep.yaml", "program: train.py\nmetric: {name: loss}\nparameters:\n  lr: {values: [1]}\n")
    write(old, "bad-sweep.yaml", "parameters: {x: {distribution: normal}}\n")
    write(old, "MLproject", "- not a mapping\n")
    (old / "data.py").write_bytes(b"\xff\xfe")
    git(old, "add", ".")
    git(old, "commit", "-qm", "one")
    monkeypatch.chdir(old)
    moved = json.loads(av("--output", "json", "migrate", str(old), "--yes"))["data"]
    identifier = moved["id"]
    av("checkout", "main", "--force")
    found = json.loads(av("--output", "json", "migrate", "suggest", identifier))["data"]
    assert {"train.py", ".avattributes", "av-proposals/repro.sh", "av-proposals/sweep.sweep.json"} <= set(found["files"])
    notes = "\n".join(found["notes"])
    assert "data.py: not read" in notes and "MLproject: not understood" in notes and "has no equal" in notes
    patch = (old / suggest.PATCH).read_bytes().decode()
    assert "+link_run()" in patch and "+++ b/.avattributes" in patch and (old / "train.py").read_bytes().count(b"\n") == 2

    runner = test_export.CliRunner()
    assert runner.invoke(test_export.cli, ["migrate", "suggest", identifier, "--apply"]).exit_code == 15
    command = test_export.cli.get_command(None, "migrate").get_command(None, "suggest").callback
    monkeypatch.setitem(command.__globals__, "_at_terminal", lambda: True)
    said = runner.invoke(test_export.cli, ["migrate", "suggest", identifier, "--apply"], input="n\n")
    assert "Nothing was changed" in said.output
    (old / suggest.PATCH).unlink()
    said = runner.invoke(test_export.cli, ["migrate", "suggest", identifier, "--apply"], input="y\n")
    assert said.exit_code == 0, said.output
    assert b"link_run()" in (old / "train.py").read_bytes()
    (old / suggest.PATCH).unlink()
    av("revert", "HEAD")
    assert (old / "train.py").read_bytes() == b"import mlflow\nmlflow.start_run()\n"
    assert not (old / ".avattributes").exists()


def test_apply_refuses_what_it_could_not_undo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    av("init", "--yes", "--no-repl", "--mode", "local")
    write(tmp_path, "a.txt", "a\n")
    av("add", "a.txt")
    av("commit", "-m", "a", "--no-upload")

    def refused(changes, message):
        try:
            suggest.apply(tmp_path, suggest.Suggestion(changes))
        except MigrationError as error:
            assert message in str(error), error
        else:
            raise AssertionError("applied")

    refused({"b.txt": ("x", "y")}, "not in Aether-Vault")
    refused({"a.txt": ("other", "y")}, "changed since")
    write(tmp_path, "c.txt", "c")
    refused({"c.txt": ("", "y")}, "exists now")
    write(tmp_path, "a.txt", "dirty\n")
    refused({"d.txt": ("", "y")}, "commit or stash")


def test_limits_and_a_missing_yaml_reader(tmp_path, monkeypatch):
    for n in range(3):
        write(tmp_path, f"{n}.py", "x")
    monkeypatch.setattr(suggest, "MAX_FILES", 2)
    assert len(list(suggest._files(tmp_path))) == 2
    assert suggest._yaml("[") is None and suggest._yaml("- 1") is None
    monkeypatch.setitem(sys.modules, "yaml", None)
    assert suggest._yaml("a: 1") is None
    assert editions.is_lite() in (True, False)


def test_a_big_file_is_passed_over_and_a_script_without_trackers_stays(tmp_path, monkeypatch):
    write(tmp_path, "big.py", "x = 1\n")
    monkeypatch.setattr(suggest, "MAX_BYTES", 2)
    assert suggest._read(tmp_path / "big.py") is None
    assert suggest.python_file("a.py", "x = 1\n", lite=False) == ("x = 1\n", [])

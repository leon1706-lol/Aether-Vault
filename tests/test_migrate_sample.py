"""examples/migrate-sample: the sample builder, the pointer/DVC checks, and a real `av` import of the sample tree."""
import importlib.util
import json
import shutil
import sys
import subprocess
from pathlib import Path

import pytest
from _isolated_env import subprocess_env

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "migrate-sample"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_ms_{name}", SAMPLE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make, mig = _load("make_sample"), _load("migrate")


def test_a_fetched_tree_has_no_problems_and_an_unfetched_one_names_the_pointer(tmp_path):
    make.build(tmp_path / "ok")
    assert mig.problems(tmp_path / "ok") == []
    make.build(tmp_path / "ptr", unfetched=True)
    assert mig.problems(tmp_path / "ptr") == ["model.bin is a Git LFS pointer; run `git lfs pull` first"]


def test_a_missing_dvc_output_is_reported_and_dvc_and_git_dirs_are_skipped(tmp_path):
    make.build(tmp_path)
    shutil.rmtree(tmp_path / "data")
    (tmp_path / ".dvc").mkdir()
    (tmp_path / ".dvc" / "nested.dvc").write_text("outs: []\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "pointer").write_bytes(mig.POINTER_PREFIX)
    assert mig.problems(tmp_path) == ["data (tracked by data.dvc) is missing; run `dvc pull` first"]


def test_migrate_refuses_until_the_problems_are_fixed(tmp_path, capsys):
    make.build(tmp_path, unfetched=True)
    assert mig.migrate(tmp_path, "m") == 2 and "git lfs pull" in capsys.readouterr().err
    assert not (tmp_path / ".av").exists()


def test_migrate_reports_a_failing_av_step(tmp_path, capsys):
    make.build(tmp_path)
    # `python init ...` is not a script, so the first step exits non-zero and its output is surfaced
    assert mig.migrate(tmp_path, "m", av=sys.executable) != 0 and "init" in capsys.readouterr().err


def test_migrate_imports_the_sample_with_the_real_cli(tmp_path):
    scripts = Path(sys.executable).parent
    av = next((str(p) for p in (scripts / "av.exe", scripts / "av") if p.exists()), None)
    if av is None:
        pytest.skip("av is not on PATH")
    make.build(tmp_path)
    assert mig.migrate(tmp_path, "import", av=av) == 0
    assert (tmp_path / ".avignore").read_text() == mig.IGNORE
    env = subprocess_env(tmp_path / "home")
    log = subprocess.run([av, "--output", "json", "log"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", env=env)
    assert log.returncode == 0 and "import" in log.stdout
    tree = json.loads(subprocess.run([av, "--output", "json", "ls-files"], cwd=tmp_path, capture_output=True, text=True,
                                     encoding="utf-8", env=env).stdout)
    assert "model.bin" in json.dumps(tree) and "train.py" in json.dumps(tree)

"""Fixed sample projects, one per source that can be tested from files, with the exact result each must give. After a
deliberate change of the mapping, `AV_UPDATE_GOLDEN=1` rewrites `expected.json`; read the difference before keeping it."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.migration import engine
from av_integrations.migration.state import State

GOLDEN = Path(__file__).parent / "golden"
CASES = sorted(path.name for path in GOLDEN.iterdir() if path.is_dir())


def source_of(case: str, tmp_path: Path) -> Path:
    """The case's history, its files, or both laid over each other; a package case is the one file in it."""
    stream, files = GOLDEN / case / "history.fi", GOLDEN / case / "source"
    target = tmp_path / "source"
    if stream.is_file():
        if shutil.which("git") is None:
            pytest.skip("needs git")
        subprocess.run(["git", "init", "-q", "-b", "main", str(target)], check=True)
        subprocess.run(["git", "-C", str(target), "fast-import", "--quiet"], input=stream.read_bytes(), check=True)
        subprocess.run(["git", "-C", str(target), "checkout", "-q", "main"], check=True)
    if files.is_dir():
        shutil.copytree(files, target, dirs_exist_ok=True)
    packages = sorted(target.glob("*.avpkg"))
    return packages[0] if packages else target


def result_of(case: str, tmp_path: Path) -> dict:
    plan = engine.make_plan(str(source_of(case, tmp_path)), case)
    into = tmp_path / "into"
    engine.prepare(into, plan)
    report = engine.run(into, plan["id"])
    refs = {}
    for name, ref in State(into, plan["id"]).get("refs", {}).items():
        commit = (into / ".av" / ref).read_text(encoding="utf-8").strip()
        history = []
        while commit:
            found = json.loads((into / ".av" / "commits" / f"{commit}.json").read_text(encoding="utf-8"))
            history.append({"message": found["message"], "files": {p: e["hash"] for p, e in sorted(found["tree"].items())}})
            parents = found.get("parents") or [found.get("parent")]
            commit = parents[0] or ""
        refs[name] = history
    return {"platform": plan["source"]["platform"], "state": report["state"], "counts": report["counts"], "refs": refs}


def test_there_is_a_case_for_each_kind_of_source():
    assert CASES == ["delta", "downloads", "folder", "git", "mlflow", "ollama", "package", "project", "sacred"]


def test_every_source_has_a_golden_project():
    samples = Path(__file__).parents[1] / "integrations" / "golden"
    named = {path.stem.split("-")[0] for path in samples.glob("*.json")}
    assert sorted(set(adapters.SOURCES) - named - set(CASES)) == []


@pytest.mark.parametrize("case", CASES)
def test_golden(case, tmp_path):
    found = result_of(case, tmp_path)
    expected = GOLDEN / case / "expected.json"
    if os.environ.get("AV_UPDATE_GOLDEN"):
        expected.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    assert found == json.loads(expected.read_text(encoding="utf-8"))

"""Every block of `docs/development/add-a-feature.md`, run in a copy of the project: what the page says works."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "development" / "add-a-feature.md"
#: an `sh` block, or a `python` block whose first line names its file; the comment before marks a command meant to fail
BLOCK = re.compile(r"(?P<fails><!-- this command fails -->\n)?```(?P<language>sh|python)\n(?P<body>.*?)```", re.DOTALL)
AV = "from av_cli.launcher import main; main()"


def test_the_page_marks_what_the_test_needs():
    blocks = list(BLOCK.finditer(PAGE.read_text(encoding="utf-8")))
    assert [bool(block["fails"]) for block in blocks].count(True) == 1
    assert all(block["body"].startswith(("# python/", "# tests/")) for block in blocks if block["language"] == "python")


@pytest.mark.serial
def test_the_page_builds_the_feature_it_describes(tmp_path):
    project = tmp_path / "project"
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", "build", "*.egg-info", "node_modules", "_areas", "target", "dist")
    for name in ("python", "scripts", "tests/areas", "tests/golden"):
        shutil.copytree(ROOT / name, project / name, ignore=skip)
    for name in ("pyproject.toml", "tests/test_structure.py"):
        shutil.copy2(ROOT / name, project / name)
    (tmp_path / "home").mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AV_CLIENT_EDITION")}
    env.update(HOME=str(tmp_path / "home"), USERPROFILE=str(tmp_path / "home"), PYTHONPATH=str(project / "python"),
               AV_NO_DAEMON="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

    said = ""
    for block in BLOCK.finditer(PAGE.read_text(encoding="utf-8")):
        body = block["body"]
        if block["language"] == "python":
            path = project / body.partition("\n")[0].removeprefix("# ")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
            continue
        for line in body.strip().splitlines():
            words = line.split()
            command = [sys.executable, "-c", AV, *words[1:]] if words[0] == "av" else [sys.executable, *words[1:]]
            assert words[0] in ("av", "python"), line
            done = subprocess.run(command, cwd=project, env=env, capture_output=True, encoding="utf-8", errors="replace",
                                  timeout=600)
            assert (done.returncode != 0) == bool(block["fails"]), f"{line}\n{done.stdout}{done.stderr}"
            said = done.stdout

    assert "36 g to 750 ml" in said  # the last command of the page

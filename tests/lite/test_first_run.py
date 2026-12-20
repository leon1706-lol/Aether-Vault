"""A newcomer follows the first-repository page word for word, and beginner errors name the next step."""
from __future__ import annotations

import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from .conftest import lite_process
from .registry import can_host, make_registry, registry  # noqa: F401 - fixtures

PAGE = Path(__file__).resolve().parents[2] / "docs" / "lite" / "first-repository.md"


def test_the_walkthrough_runs_as_written(tmp_path, request):
    hosted = can_host()  # without a registry (a real Lite install) the push is the one step left out
    url = request.getfixturevalue("registry").url if hosted else "https://registry.example.com"
    cwd, started, ran = tmp_path, time.monotonic(), []
    for block in re.findall(r"```bash\n(.*?)```", PAGE.read_text(encoding="utf-8"), re.S):
        for line in block.strip().splitlines():
            words = shlex.split(line.replace("https://registry.example.com", url))
            if words[0] == "pip":
                continue  # the CI job `lite-install` installs the wheel before running this
            if words[0] == "mkdir":
                (cwd / words[1]).mkdir()
            elif words[0] == "cd":
                cwd /= words[1]
            elif words[0] == "python":
                subprocess.run([sys.executable, *words[1:]], cwd=cwd, check=True)
            else:
                assert words[0] == "av", line
                if words[1:] == ["push"] and not hosted:
                    continue
                remote = words[1:] == ["push"] or words[1] == "remote"
                result = lite_process(cwd, *words[1:], no_network=not remote)
                assert result.returncode == 0, f"{line}\n{result.stdout}{result.stderr}"
                ran.append(words[1])
    assert {"init", "add", "commit", "log", "restore", "fsck", "gc", "remote"} <= set(ran)
    assert ("push" in ran) is hosted
    assert time.monotonic() - started <= 90


def test_beginner_errors_name_the_next_step(tmp_path):
    def error(*args) -> str:
        result = lite_process(tmp_path, *args)
        return result.stdout + result.stderr

    assert "av init" in error("status")
    assert lite_process(tmp_path, "init", "--yes").returncode == 0
    assert "av add" in error("commit", "-m", "empty")
    assert "av remote add origin" in error("push")
    assert "av edition --set main" in error("run", "start")
    (tmp_path / "a.txt").write_text("base\n", encoding="utf-8")
    for step in (("add", "a.txt"), ("commit", "-m", "base"), ("branch", "other"), ("checkout", "other")):
        assert lite_process(tmp_path, *step).returncode == 0
    (tmp_path / "a.txt").write_text("theirs\n", encoding="utf-8")
    for step in (("add", "a.txt"), ("commit", "-m", "theirs"), ("checkout", "main")):
        assert lite_process(tmp_path, *step).returncode == 0
    (tmp_path / "a.txt").write_text("ours\n", encoding="utf-8")
    for step in (("add", "a.txt"), ("commit", "-m", "ours")):
        assert lite_process(tmp_path, *step).returncode == 0
    assert "av merge --resolve" in error("merge", "other")

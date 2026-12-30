"""The GitHub Action and the GitLab template: their scripts are run for real, and no input is read as shell code."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
ACTION = yaml.safe_load((ROOT / "integrations" / "github-action" / "action.yml").read_text(encoding="utf-8"))


class _Gitlab(yaml.SafeLoader):
    pass


TEMPLATE = yaml.load((ROOT / "integrations" / "gitlab" / "aether-vault.yml").read_text(encoding="utf-8"),
                     Loader=_Gitlab)[".aether-vault"]
posix = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the scripts are for Linux runners")


def run(script: str, cwd: Path, tmp_path: Path, **variables: str) -> Path:
    shim = tmp_path / "bin" / "av"
    shim.parent.mkdir(exist_ok=True)
    shim.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m av_cli.main "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    env = {**os.environ, "PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": str(ROOT / "python"),
           "AV_NO_DAEMON": "1", **variables}
    done = subprocess.run(["bash", "-c", script], cwd=cwd, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    return cwd


def test_inputs_reach_the_action_only_as_variables():
    for step in ACTION["runs"]["steps"]:
        assert "${{" not in step["run"], step["name"]
    used = {v for step in ACTION["runs"]["steps"] for v in step.get("env", {}).values()}
    assert {f"${{{{ inputs.{name} }}}}" for name in ACTION["inputs"]} <= used


@posix
def test_the_action_commits_what_a_job_produced(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "model $(touch pwned).bin").write_bytes(b"weights")
    empty = {name: "" for name in ("AV_REMOTE_URL", "AV_API_TOKEN", "AV_PROJECT", "AV_REF")}
    run(ACTION["runs"]["steps"][-1]["run"], tmp_path, tmp_path, AV_DIRECTORY=str(repo),
        AV_OUTPUTS="model $(touch pwned).bin\n", AV_MESSAGE="from CI; touch pwned", **empty)
    assert (repo / ".av").is_dir() and not list(tmp_path.rglob("pwned"))
    log = subprocess.run([sys.executable, "-m", "av_cli.main", "log"], cwd=repo, capture_output=True, text=True,
                         env={**os.environ, "PYTHONPATH": str(ROOT / "python"), "AV_NO_DAEMON": "1"})
    assert "from CI" in log.stdout


@posix
def test_the_gitlab_template_prepares_and_commits(tmp_path):
    variables = {**TEMPLATE["variables"], "AV_INSTALL": "", "AV_OUTPUTS": "out.txt"}
    run("\n".join(TEMPLATE["before_script"] + TEMPLATE["script"]), tmp_path, tmp_path, **variables)
    (tmp_path / "av-data" / "out.txt").write_bytes(b"result")
    run("\n".join(TEMPLATE["after_script"]), tmp_path, tmp_path, **variables, CI_JOB_STATUS="failed")
    assert not list((tmp_path / "av-data" / ".av" / "commits").iterdir())
    run("\n".join(TEMPLATE["after_script"]), tmp_path, tmp_path, **variables)
    assert len(list((tmp_path / "av-data" / ".av" / "commits").glob("*.json"))) == 1

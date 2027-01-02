"""C5: the full agent loop printed in docs/agents/for-agents.md runs as written against a scratch repository."""
import shutil
import re
import subprocess
import sys
from pathlib import Path

from _isolated_env import point_at_dead_registry, subprocess_env

DOC = Path(__file__).resolve().parents[1] / "docs" / "agents" / "for-agents.md"


def _loop_source() -> str:
    text = DOC.read_text(encoding="utf-8")
    section = text.split("## A full loop: status, add, commit, gate, promote, handoff", 1)[1].split("\n## ", 1)[0]
    return re.search(r"```python\n(.*?)```", section, re.S).group(1)


def test_the_documented_loop_runs_and_promotes_only_improvements(tmp_path):
    env = subprocess_env(tmp_path / "home", NO_COLOR="1")
    scripts = Path(sys.executable).parent
    # A Windows system install keeps console scripts in Scripts/, a venv next to the interpreter.
    found = [p for d in (scripts, scripts / "Scripts") for p in (d / "av.exe", d / "av") if p.is_file()]
    av = str(found[0]) if found else shutil.which("av")
    assert av, "the av console script is not installed"
    init = subprocess.run([av, "init", "--mode", "local", "--yes", "--no-repl"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8")
    assert init.returncode == 0, init.stderr
    point_at_dead_registry(tmp_path)
    (tmp_path / "loop.py").write_text(_loop_source(), encoding="utf-8")
    run = subprocess.run([sys.executable, "loop.py"], cwd=tmp_path, env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    # step 0 (0.50) and step 1 (0.40) improve; step 2 (0.45) regresses and is not promoted
    assert "best 0.4" in run.stdout and "best-0" in run.stdout and "best-1" in run.stdout and "best-2" not in run.stdout

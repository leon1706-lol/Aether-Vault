"""AV starts its own processes from project folders: a folder there named like one of AV's packages is not imported."""
from __future__ import annotations

import runpy
import subprocess
import sys
from pathlib import Path

from av_engine import isolated
from av_engine.fsutil import module_command


def test_a_planted_package_is_not_imported(tmp_path):
    (tmp_path / "av_cli").mkdir()
    (tmp_path / "av_cli" / "__init__.py").write_text("open('RAN', 'w').close()\n")
    (tmp_path / "runpy.py").write_text("open('RAN', 'w').close()\n")
    done = subprocess.run([*module_command("av_cli.main"), "--version"], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "RAN").exists()


def test_the_runner_hands_on_the_arguments(monkeypatch):
    ran = {}
    here = str(Path(isolated.__file__).parent)
    monkeypatch.setattr(sys, "path", [here, "kept"])
    monkeypatch.setattr(sys, "argv", ["isolated.py", "some.module", "--flag"])
    monkeypatch.setattr(runpy, "run_module", lambda name, **how: ran.update(name=name, argv=list(sys.argv)))
    isolated.main()
    assert ran == {"name": "some.module", "argv": ["isolated.py", "--flag"]}
    assert sys.path == ["kept", str(Path(here).parent)]

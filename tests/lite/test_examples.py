"""The eight AV Lite examples run as written, on a simulated Lite install."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from .registry import make_registry, registry  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "lite"

EXPECTED = {
    "01-version-a-model.py": "more training",
    "02-safetensors-checkpoint.py": "changed layers.0.weight",
    "03-track-a-dataset.py": "data/test.csv",
    "04-compare-checkpoints.py": "changed tensors: ['layers.0.weight', 'layers.1.weight']",
    "05-restore-previous-model.py": "model.bin now holds: good weights",
    "06-python-sdk.py": "sound: True",
    "08-upgrade-to-main.py": "No repository conversion needed.",
}


def run(script: str, *args: str) -> str:
    env = {**os.environ, "AV_CLIENT_EDITION": "lite", "AV_NO_DAEMON": "1", "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": str(ROOT / "python")}
    result = subprocess.run([sys.executable, str(EXAMPLES / script), *args], env=env, capture_output=True,
                            encoding="utf-8", errors="replace", timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_every_example_is_listed():
    scripts = sorted(p.name for p in EXAMPLES.glob("[0-9]*.py"))
    assert scripts == sorted([*EXPECTED, "07-sync-with-remote.py"])
    assert all(name in (EXAMPLES / "README.md").read_text(encoding="utf-8") for name in scripts)


@pytest.mark.parametrize("script", sorted(EXPECTED))
def test_example_runs(script, tmp_path):
    assert EXPECTED[script] in run(script, str(tmp_path / "work"))


def test_sync_example_pushes_and_clones(registry, tmp_path):  # noqa: F811
    assert "the clone holds: weights to share" in run("07-sync-with-remote.py", str(tmp_path / "work"), registry.url)

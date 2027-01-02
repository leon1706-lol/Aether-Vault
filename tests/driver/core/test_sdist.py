"""AV Driver's sdist builds on its own: it carries the C++ headers it shares with the engine."""
from __future__ import annotations

import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

DRIVER = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-driver"


def test_the_sdist_carries_the_shared_headers(tmp_path):
    pytest.importorskip("setuptools_scm")
    # No coverage in the child: from this folder it would record the Driver's files under paths the report cannot find.
    env = {name: value for name, value in os.environ.items() if not name.startswith("COVERAGE_")}
    done = subprocess.run([sys.executable, "setup.py", "-q", "egg_info", "--egg-base", str(tmp_path),
                           "sdist", "--dist-dir", str(tmp_path)], cwd=DRIVER, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    with tarfile.open(next(tmp_path.glob("*.tar.gz"))) as archive:
        names = {name.partition("/")[2] for name in archive.getnames()}
    assert {"native/common/win_text.h", "native/src/core/win_path.h", "LITE_FLOOR"} <= names
    assert "native/common/README.md" not in names
    assert not (DRIVER / "native" / "common").exists()  # the copy is made in the release tree only

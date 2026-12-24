"""The C ABI client, compiled with this machine's compiler and run against a real runtime."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_driver.core import runtime

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def programs(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("av_driver_native_build", ROOT / "packaging/aether-vault-driver/native/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        return module.build(tmp_path_factory.mktemp("cabi"))
    except Exception as error:  # pragma: no cover - a machine without a C++ compiler
        if "vcvarsall" in str(error) or "Microsoft Visual C++" in str(error):
            pytest.skip(f"no C++ compiler: {error}")
        raise


def run_program(program, *args):
    return subprocess.run([str(program), *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=200)


def test_without_a_runtime_it_says_so(programs, driver_home):
    for program in programs.values():
        done = run_program(program)
        assert done.returncode == 28 and "not running" in done.stderr


@pytest.mark.skipif(sys.platform != "win32" and not os.path.exists("/dev/fuse"), reason="needs a filesystem driver")
def test_mount_status_and_errors_over_the_signed_protocol(programs, driver_home, repo, tmp_path_factory, monkeypatch):
    """Paths with non-ASCII letters: the client must sign exactly the text the runtime rebuilds."""
    if not any(api.filesystem_drivers().values()):  # pragma: no cover - a runner without Dokany or FUSE
        pytest.skip("needs a filesystem driver")
    monkeypatch.setenv("AV_DRIVER_IDLE_SECONDS", "60")
    (repo / "a.txt").write_bytes(b"hello")
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    api.enable(["fs"])
    base = tmp_path_factory.mktemp("cmnt")
    point = base / "Bücher ✓"
    point.mkdir()
    served = runtime.Runtime()
    thread = threading.Thread(target=served.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 10
        while runtime.running() is None and time.time() < deadline:
            time.sleep(0.02)
        done = run_program(programs["mount"], repo, "HEAD", point)
        assert done.returncode == 0, done.stderr
        mounts = json.loads(done.stdout)["mounts"]
        assert len(mounts) == 1 and mounts[0]["path"] == str(point)
        assert json.loads(run_program(programs["status"]).stdout) == {"mounts": []}
        assert run_program(programs["mount"], repo, "no-such-ref", point).returncode == 15
        (point / "full").write_text("x")
        done = run_program(programs["mount"], repo, "HEAD", point)
        assert done.returncode == 29 and "empty" in done.stderr
        (driver_home / "run" / "secret").write_text("00" * 32)
        done = run_program(programs["status"])
        assert done.returncode == 12, (done.returncode, done.stderr)
    finally:
        served.request_stop("test")
        thread.join(15)

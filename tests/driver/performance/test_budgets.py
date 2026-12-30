"""What a mounted, idle Driver may take. A budget, not a benchmark: it catches a doubled buffer or a heavy import."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from av_driver import api
from av_driver.bench import run

IDLE_PEAK_MB = 90  # about 50 here; the runtime of an idle mount

_DOKANY = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "dokan2.dll")
pytestmark = pytest.mark.skipif(
    not (os.path.isfile(_DOKANY) if sys.platform == "win32" else sys.platform == "linux" and os.path.exists("/dev/fuse")),
    reason="needs Dokany or FUSE")


def test_a_mounted_idle_runtime_stays_within_its_memory(repo, tmp_path_factory, monkeypatch):
    from click.testing import CliRunner

    from av_cli.main import cli

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))  # a mount may not lie inside the repository
    (repo / "a.bin").write_bytes(os.urandom(100_000))
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    mounting = run.Mounting(repo)
    api.enable(["core", "io", "security", "cache", "data", "fs"])
    try:
        mounting.mount()
        mounting.sample()
        assert mounting.used and mounting.used[-1]["memory_mb"] < IDLE_PEAK_MB, mounting.used
    finally:
        mounting.unmount()
        api.stop()


@pytest.mark.skipif(sys.platform != "linux", reason="the figure comes from /proc")
def test_the_peak_is_the_runtimes_own_and_not_its_parents():
    """A large parent (a test run, a training job) must not show up in the runtime's figure."""
    held = bytearray(300 << 20)
    held[::4096] = b"x" * len(held[::4096])
    said = subprocess.run([sys.executable, "-c", "from av_driver.core.runtime import peak_memory_mb; print(peak_memory_mb())"],
                          check=True, capture_output=True, text=True).stdout
    assert float(said) < 200, said

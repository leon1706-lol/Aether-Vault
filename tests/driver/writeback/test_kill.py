"""The process ends without warning at every named point of a write-back: no acknowledged write is lost, no false
conflict appears, and the next start finishes the work."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest
from click.testing import CliRunner

from av_driver.core import faults
from av_sdk import storage
from python.av_cli.main import cli

PROGRAM = """
import sys
from pathlib import Path
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.fs.overlay import Overlay
from av_driver.fs.writeback import Writer
from av_driver.io.engine import Engine
from av_sdk import storage

root, work, verb = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
repository = storage.open_repository(root)
cache = Cache(work / "cache", budget_bytes=1 << 30)
engine = Engine(repository.objects, cache.partial_dir(), workers=1, inflight_bytes=1 << 24)
overlay = Overlay(repository.resolve("work") if not (work / "up" / "meta.json").is_file() else
                  repository.resolve(__import__("json").loads((work / "up" / "meta.json").read_text())["commit"]),
                  ObjectService(cache, engine, "t", MemoryCache(1 << 20)), work / "up", adopt=True)
writer = Writer(overlay, root, "work", name="k", settle=0.0)
if verb == "write":
    for name in ("one.bin", "two.bin"):
        handle = overlay.create(1, name)
        overlay.write(handle, 0, name.encode() * 100)
        overlay.release(handle)
        print("ack", name, flush=True)
    overlay.unlink(1, "a.txt")
    print("gone a.txt", flush=True)
writer.run_once(final=True)
status = writer.status()
assert not status["online"] and not status["local"] and not status["conflicts"] and not status["last_error"], status
print("done", flush=True)
engine.close()
cache.close()
"""

POINTS = ["overlay.before-journal", "overlay.after-journal", "writeback.before-commit", "writeback.after-commit",
          "overlay.before-rewrite", "writeback.after-adopt"]


@pytest.mark.parametrize("name", POINTS)
def test_killed_at_every_point(repo, tmp_path_factory, name):
    pytest.importorskip("aether_core")
    (repo / "a.txt").write_text("alpha")
    for args in (["remote", "set-url", "origin", "http://127.0.0.1:9"], ["add", "."], ["commit", "-m", "start", "--no-upload"], ["branch", "work"], ["checkout", "work"],
                 ["checkout", "main"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    assert "localhost:8000" not in (repo / ".av" / "config").read_text()  # never the developer's own registry
    work = tmp_path_factory.mktemp("work")

    def run(verb: str, fault: str = "") -> subprocess.CompletedProcess[str]:
        env = {**os.environ, faults.VARIABLE: fault, "AV_NO_DAEMON": "1"}
        return subprocess.run([sys.executable, "-c", PROGRAM, str(repo), str(work), verb], env=env, capture_output=True,
                              text=True, timeout=120)

    first = run("write", name)
    assert first.returncode == 77, first.stdout + first.stderr
    acknowledged = [line.split()[1] for line in first.stdout.splitlines() if line.startswith("ack ")]
    deleted = "gone a.txt" in first.stdout
    second = run("finish")
    assert second.returncode == 0 and "done" in second.stdout, second.stdout + second.stderr
    repository = storage.open_repository(repo)
    held = repository.resolve("work").files
    for written in acknowledged:
        assert held[written].size == len(written) * 100, (name, written)
    assert "a.txt" not in held if deleted else True
    assert not [b for b in repository.branches() if b.startswith("writeback/")]
    result = CliRunner().invoke(cli, ["fsck"])
    assert result.exit_code == 0, result.output

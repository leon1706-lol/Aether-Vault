"""The process ends without warning at every named point of a write-back to a source: nothing acknowledged is lost, no
false conflict appears, and the next start finishes the work."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from av_driver.core import faults

PROGRAM = """
import sys
from pathlib import Path
from av_driver.cache.store import Cache
from av_driver.lake.blocks import Blocks
from av_driver.lake.host import LakeOverlay
from av_driver.lake.listing import entry_of
from av_driver.lake.writeback import Uploader
from av_sdk import storage
from av_sdk.storage import Snapshot

root, work, verb = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
library = storage.data_sources()
source = library.open_source(str(root))
cache = Cache(work / "cache", budget_bytes=1 << 30)
blocks = Blocks(source, cache, "t", work / "blocks", errors=library.SourceError)
files = {e.path: entry_of(e.path, e.size, e.version) for e in source.entries()}
overlay = LakeOverlay(str(root), blocks, Snapshot("", str(root), 0.0, files, verified=False), work / "up")
writer = Uploader(overlay, source, library.SourceError, settle=0.0)
if verb == "write":
    for name in ("one.bin", "two.bin"):
        handle = overlay.create(1, name)
        overlay.write(handle, 0, name.encode() * 100)
        overlay.release(handle)
        print("ack", name, flush=True)
    overlay.unlink(1, "a.txt")
    print("gone a.txt", flush=True)
    overlay.rename(1, "b.txt", 1, "c.txt")
    print("moved b.txt", flush=True)
for _ in range(2):
    writer.run_once(final=True)
status = writer.status()
assert not status["local"] and not status["conflicts"] and not status["last_error"], status
print("done", flush=True)
blocks.close()
cache.close()
"""

POINTS = ["overlay.before-journal", "overlay.after-journal", "lake.before-upload", "lake.after-upload",
          "overlay.before-rewrite"]


@pytest.mark.parametrize("name", POINTS)
def test_killed_at_every_point(tmp_path, name):
    root, work = tmp_path / "source", tmp_path / "work"
    root.mkdir()
    work.mkdir()
    (root / "a.txt").write_text("alpha")
    (root / "b.txt").write_text("beta")

    def run(verb: str, fault: str = "") -> subprocess.CompletedProcess[str]:
        env = {**os.environ, faults.VARIABLE: fault}
        return subprocess.run([sys.executable, "-c", PROGRAM, str(root), str(work), verb], env=env, capture_output=True,
                              text=True, timeout=120)

    first = run("write", name)
    assert first.returncode == 77, first.stdout + first.stderr
    acknowledged = [line.split()[1] for line in first.stdout.splitlines() if line.startswith("ack ")]
    second = run("finish")
    assert second.returncode == 0 and "done" in second.stdout, second.stdout + second.stderr
    held = {p.name: p.read_bytes() for p in root.iterdir()}
    for written in acknowledged:
        assert held[written] == written.encode() * 100, (name, written)
    if "gone a.txt" in first.stdout:
        assert "a.txt" not in held
    if "moved b.txt" in first.stdout:
        assert held.get("c.txt") == b"beta" and "b.txt" not in held
    assert not [n for n in held if ".conflict-" in n or n.startswith(".")], held

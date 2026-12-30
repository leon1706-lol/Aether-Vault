"""The process ends without warning while an editable folder is committed, checkpointed, remembered, repaired or
unmounted: no acknowledged write is lost, asking again succeeds, and no false conflict appears."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from av_sdk import storage
from python.av_cli.main import cli
from tests.driver.killing import Killed

MOUNT = """
import sys
from pathlib import Path
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager
from av_sdk import storage
from tests.driver.filesystem.test_manager import FakeAdapter

class Adapter(FakeAdapter):
    def unmount(self, point):  # a mount of the process that died has no thread here
        self.unmounted.append(point)
        if point in self.stop:
            self.stop[point].set()

root, work, scenario, verb = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]
adapter = Adapter()
manager_mod.release_stale(adapter)
manager = MountManager(adapter, wait=20)
point = work / "m"
point.mkdir(exist_ok=True)
record = manager.mount({"path": str(point), "repo": {"kind": "local", "root": root}, "name": "work", "mode": "overlay"})
host = adapter.hosts[record["path"]]

def write(name, data):
    try:
        handle = host.open(host.lookup(1, name), 0o2 | 0o1000)
    except Exception:
        handle = host.create(1, name)
    host.write(handle, 0, data)
    host.release(handle)

def read(name):
    handle = host.open(host.lookup(1, name))
    try:
        return host.read(handle, 0, 1 << 16)
    finally:
        host.release(handle)

def pending():
    return any(manager.diff("work").values())

if scenario == "commit":
    if verb == "write":
        write("made.txt", b"made here")
        print("ack", flush=True)
        manager.commit("work", "from the folder")
        manager.unmount("work")
    else:
        held = storage.open_repository(root).branches().get("overlay-work")
        if pending():
            done = manager.commit("work", "again")
            assert held is None or done["commit"] == held, "a second commit of the same changes"
        files = storage.open_repository(root).resolve("overlay-work").files
        assert files["made.txt"].size == len(b"made here") and not pending()
        manager.unmount("work")
elif scenario == "points":
    if verb == "write":
        write("a.bin", b"one")
        manager.restore_points("work", "create")
        write("a.bin", b"two")
        manager.restore_points("work", "restore", 1)
    else:
        # Stopped while remembering: nothing was recorded and "one" stands. Stopped while going back: "two" stands, and
        # both states are still there.
        kept = read("a.bin")
        assert kept == (b"two" if manager.restore_points("work")["points"] else b"one"), kept
        manager.restore_points("work", "create")
        listed = manager.restore_points("work")["points"]
        assert listed and all(p["bytes"] >= 3 for p in listed), listed
        manager.restore_points("work", "restore", listed[0]["id"])
        assert read("a.bin") in (b"one", b"two")
        assert not list(host.points_dir.glob("*.partial"))
        manager.unmount("work", discard=True)
print("done", flush=True)
"""

INTO = """
import sys
from pathlib import Path
from av_driver.fs import manager as manager_mod
from av_driver.fs.manager import MountManager
from av_sdk import storage
from tests.driver.filesystem.test_manager import FakeAdapter

class Adapter(FakeAdapter):
    def unmount(self, point):  # a mount of the process that died has no thread here
        self.unmounted.append(point)
        if point in self.stop:
            self.stop[point].set()

root, work, scenario, verb = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]
adapter = Adapter()
manager_mod.release_stale(adapter)
manager = MountManager(adapter, wait=20)
point = work / "m"
point.mkdir(exist_ok=True)
from tests.driver.stubregistry import StubRegistry
registry = StubRegistry(Path(root), project_id=storage.open_repository(root).project_id)
record = manager.mount({"path": str(point), "repo": {"kind": "remote", "url": registry.url, "project": "demo"}, "ref": "main",
                        "name": "work", "mode": "overlay"})
host = adapter.hosts[record["path"]]

def write(name, data):
    try:
        handle = host.open(host.lookup(1, name), 0o2 | 0o1000)
    except Exception:
        handle = host.create(1, name)
    host.write(handle, 0, data)
    host.release(handle)

def read(name):
    handle = host.open(host.lookup(1, name))
    try:
        return host.read(handle, 0, 1 << 16)
    finally:
        host.release(handle)

def pending():
    return any(manager.diff("work").values())

kept = work / "kept"
if verb == "write":
    write("made.txt", b"made here")
    print("ack", flush=True)
    manager.commit("work", "from the folder", into=str(kept))
else:
    held = storage.open_repository(kept).branches().get("overlay-work") if (kept / ".av" / "HEAD").is_file() else None
    if pending():
        done = manager.commit("work", "again", into=str(kept))
        assert held is None or done["commit"] == held, "a second commit of the same changes"
    files = storage.open_repository(kept).resolve("overlay-work").files
    assert files["made.txt"].size == len(b"made here") and not pending()
    assert read("made.txt") == b"made here" and read("a.txt") == b"alpha"
manager.unmount("work")
registry.stop()
print("done", flush=True)
"""

CHECKPOINT = """
import json, sys
from pathlib import Path
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.fs import checkpoints
from av_driver.fs.overlay import Overlay
from av_driver.io.engine import Engine
from av_sdk import storage

root, work, verb = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
repository = storage.open_repository(root)
cache = Cache(work / "cache", budget_bytes=1 << 30)
engine = Engine(repository.objects, cache.partial_dir(), workers=1, inflight_bytes=1 << 24)
meta = work / "up" / "meta.json"
start = json.loads(meta.read_text())["commit"] if meta.is_file() else "HEAD"
overlay = Overlay(repository.resolve(start), ObjectService(cache, engine, "t", MemoryCache(1 << 20)), work / "up", adopt=True)
committer = checkpoints.Committer(overlay, root, "training", settle=0.0)
if verb == "write":
    for name in ("one.bin", "two.bin"):
        handle = overlay.create(1, name)
        overlay.write(handle, 0, name.encode() * 100)
        overlay.release(handle)
        print("ack", name, flush=True)
committer.run_once(final=True)
assert committer.last_error is None, committer.last_error
assert not any(overlay.diff().values()), overlay.diff()
print("done", flush=True)
engine.close()
cache.close()
"""

REPAIR = """
import sys
from pathlib import Path
from av_driver.cache.store import Cache
from av_driver.fs import repair
from av_sdk import storage

root, work, verb = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
repository = storage.open_repository(root)
digest = repository.resolve("HEAD").files["a.txt"].pieces[0].digest
held = repository.objects.local_path(digest)
cache = Cache(work / "cache", budget_bytes=1 << 30)
if verb == "write":
    spare = cache.path_of(digest)
    spare.parent.mkdir(parents=True, exist_ok=True)
    spare.write_bytes(held.read_bytes())
    held.chmod(0o644)
    held.write_bytes(b"rot")
report = repair.run_pass(cache, roots=[root], throttle=1.0)
assert report["complete"] and not report["lost"], report
assert held.read_bytes() == b"alpha"
print("done", flush=True)
cache.close()
"""


@pytest.fixture
def project(repo, tmp_path_factory, monkeypatch):
    pytest.importorskip("aether_core")
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))
    (repo / "a.txt").write_bytes(b"alpha")
    for args in (["remote", "set-url", "origin", "http://127.0.0.1:9"], ["add", "a.txt"], ["commit", "-m", "start", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    assert "localhost:8000" not in (repo / ".av" / "config").read_text()  # never the developer's own registry
    return repo, tmp_path_factory.mktemp("work")


def sound(repo) -> None:
    result = CliRunner().invoke(cli, ["fsck"])
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("name", ["commit.before-freeze", "commit.after-commit", "commit.before-adopt",
                                  "unmount.before-drain", "unmount.after-drain"])
def test_killed_while_committing_or_unmounting(project, name):
    repo, work = project
    program = Killed(MOUNT, work, repo, work, "commit")
    program.kill_then_finish(name)
    assert program.checked() == []
    branches = storage.open_repository(repo).branches()
    assert "overlay-work" in branches
    sound(repo)


@pytest.mark.parametrize("name", ["commit.before-freeze", "commit.after-commit", "commit.before-adopt"])
def test_killed_while_committing_a_registry_folder_into_a_repository(project, name):
    repo, work = project
    program = Killed(INTO, work, repo, work, "into")
    program.kill_then_finish(name)
    assert program.checked() == []
    assert "overlay-work" in storage.open_repository(work / "kept").branches()


@pytest.mark.parametrize("name", ["point.after-files", "point.before-record", "point.mid-restore"])
def test_killed_while_remembering_or_going_back(project, name):
    repo, work = project
    program = Killed(MOUNT, work, repo, work, "points")
    program.kill_then_finish(name)
    assert program.checked() == []
    sound(repo)


@pytest.mark.parametrize("name", ["checkpoint.before-commit", "checkpoint.after-commit"])
def test_killed_while_checkpointing(project, name):
    repo, work = project
    program = Killed(CHECKPOINT, work, repo, work)
    said, _ = program.kill_then_finish(name)
    assert program.checked() == []
    held = storage.open_repository(repo).resolve("training").files
    for line in said.splitlines():
        if line.startswith("ack "):
            assert held[line[4:]].size == len(line[4:]) * 100, (name, line)
    sound(repo)


@pytest.mark.parametrize("name", ["repair.before-replace", "repair.after-replace"])
def test_killed_while_repairing(project, name):
    repo, work = project
    program = Killed(REPAIR, work, repo, work)
    program.kill_then_finish(name)
    assert program.checked() == []
    sound(repo)

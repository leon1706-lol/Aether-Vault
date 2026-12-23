"""A real Dokany mount of a real repository, used by ordinary Windows file calls. Runs only where Dokany is installed."""
from __future__ import annotations

import hashlib
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not os.path.isfile(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "dokan2.dll")),
    reason="needs Windows with Dokany installed")

from click.testing import CliRunner  # noqa: E402

from av_cli.main import cli  # noqa: E402
from av_driver.errors import DriverError  # noqa: E402
from av_driver.fs.adapters.windows import DokanAdapter  # noqa: E402
from av_driver.fs.manager import MountManager  # noqa: E402


@pytest.fixture
def project(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))
    (repo / "a.txt").write_bytes(b"hello vault\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "big.dat").write_bytes(os.urandom(3_000_000))
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    point = tmp_path_factory.mktemp("mnt")
    manager = MountManager(DokanAdapter(), wait=30)
    yield manager, repo, point
    manager.unmount_all()


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_read_only_mount_reads_exactly_the_commit(project):
    manager, repo, point = project
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": "ro"})
    assert sorted(os.listdir(point)) == ["a.txt", "sub"]
    assert open(point / "a.txt", "rb").read() == b"hello vault\n"
    assert digest(point / "sub" / "big.dat") == digest(repo / "sub" / "big.dat")
    assert os.path.getsize(point / "sub" / "big.dat") == 3_000_000
    assert open(point / "SUB" / "BIG.DAT", "rb").read(4) == open(repo / "sub" / "big.dat", "rb").read(4)  # names ignore case
    with open(point / "sub" / "big.dat", "rb") as handle:
        handle.seek(1_234_567)
        assert handle.read(100) == open(repo / "sub" / "big.dat", "rb").read()[1_234_567:1_234_667]
    for attempt in (lambda: open(point / "new.txt", "wb"), lambda: open(point / "a.txt", "ab"), lambda: os.remove(point / "a.txt"),
                    lambda: os.mkdir(point / "d"), lambda: os.rename(point / "a.txt", point / "b.txt")):
        with pytest.raises(OSError):
            attempt()
    with pytest.raises(FileNotFoundError):
        open(point / "missing", "rb")
    manager.unmount("ro")
    assert os.listdir(point) == []


def test_overlay_mount_edits_and_commits(project):
    manager, repo, point = project
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": "rw", "mode": "overlay"})
    (point / "new.txt").write_bytes(b"created on windows")
    os.mkdir(point / "out")
    (point / "out" / "y.txt").write_bytes(b"y")
    with open(point / "a.txt", "ab") as handle:
        handle.write(b"edited\n")
    os.rename(point / "sub" / "big.dat", point / "sub" / "renamed.dat")
    os.remove(point / "out" / "y.txt")
    os.rmdir(point / "out")
    assert open(point / "a.txt", "rb").read() == b"hello vault\nedited\n"
    assert manager.diff("rw") == {"added": ["new.txt", "sub/renamed.dat"], "modified": ["a.txt"], "removed": ["sub/big.dat"]}
    done = manager.commit("rw", "from windows", "ovl")
    assert manager.diff("rw") == {"added": [], "modified": [], "removed": []}
    assert sorted(os.listdir(point)) == ["a.txt", "new.txt", "sub"] and open(point / "new.txt", "rb").read() == b"created on windows"
    assert (repo / "a.txt").read_bytes() == b"hello vault\n" and done["branch"] == "ovl"
    manager.unmount("rw")


def test_names_windows_cannot_show_fail_the_mount_or_are_renamed(project):
    manager, repo, point = project
    import json

    commit = json.loads(next((repo / ".av" / "commits").glob("*.json")).read_text())
    entry = commit["tree"]["a.txt"]
    from av_sdk import storage

    tree = storage.open_repository(repo)
    snapshot = tree.resolve("HEAD")
    one = snapshot.files["a.txt"]
    from dataclasses import replace

    odd = replace(snapshot, files={"a.txt": one, "A.TXT": one, "nul": one})
    spec = {"path": str(point), "repo": {"kind": "local", "root": str(repo)}, "name": "odd"}
    assert entry["size"] == 12
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(type(tree), "resolve", lambda self, ref, **kw: odd)
        with pytest.raises(DriverError) as caught:
            manager.mount(spec)
        assert caught.value.reason == "mount_failed" and "--rename-conflicts" in str(caught.value)
        with pytest.raises(DriverError):
            manager.mount({**spec, "mode": "overlay", "rename_conflicts": True})
        done = manager.mount({**spec, "rename_conflicts": True})
    assert done["renamed"] == 2 and sorted(os.listdir(point)) == ["A.TXT", "a (2).txt", "nul_"]
    assert open(point / "nul_", "rb").read() == b"hello vault\n"
    manager.unmount("odd")

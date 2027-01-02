"""All versions of a repository in one folder: every branch, tag and commit, each read only when opened."""
from __future__ import annotations

import subprocess
import sys

import pytest
from click.testing import CliRunner

from av_engine import refs
from av_cli import main
from av_driver import api
from av_driver.cache.memory import MemoryCache
from av_driver.cache.ranged import RangedReader
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.fs.adapters import default_adapter
from av_driver.fs.history import BRANCHES, COMMITS, TAGS, HistoryHost
from av_driver.fs.manager import MountManager
from av_driver.io.engine import Engine
from av_driver.rules import history
from av_sdk import storage


def run(*args: str) -> None:
    result = CliRunner().invoke(main.cli, list(args))
    assert result.exit_code == 0, result.output


@pytest.fixture
def repository(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    run("init")
    assert "localhost:8000" not in (root / ".av" / "config").read_text()  # never the developer's own registry
    commits = []
    for text in ("first", "second"):
        (root / "sub").mkdir(exist_ok=True)
        (root / "sub" / "note.txt").write_text(text)
        run("add", ".")
        run("commit", "-m", text, "--no-upload")
        commits.append(refs.resolve_rev(root, "HEAD"))
    run("tag", "v1.0", commits[0])
    refs.write_ref(root, "refs/heads/feature/x", commits[0], "branch")
    return root, commits


@pytest.fixture
def host(repository, tmp_path):
    root, _ = repository
    opened = storage.open_repository(root)
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    engine = Engine(opened.objects, cache.partial_dir(), workers=2, inflight_bytes=1 << 26)
    service = ObjectService(cache, engine, "test", MemoryCache(1 << 20))
    yield HistoryHost(opened, service, RangedReader(service, opened.objects, MemoryCache(1 << 20)), fold_case=True)
    engine.close()
    cache.close()


def walk(host, ino, *parts):
    for part in parts:
        ino = host.lookup(ino, part)
    return ino


def read(host, *parts) -> bytes:
    ino = walk(host, 1, *parts)
    handle = host.open(ino)
    try:
        return host.read(handle, 0, 1 << 20)
    finally:
        host.release(handle)


def names(host, ino) -> list[str]:
    return [name for name, _ino, _kind in host.readdir(ino)]


def test_every_ref_is_a_folder_with_its_own_content(host, repository):
    _root, (first, second) = repository
    assert names(host, 1) == ["branches", "tags", "commits"]
    assert names(host, BRANCHES) == ["feature%2Fx", "main"]
    assert names(host, TAGS) == ["v1.0"] and sorted(names(host, COMMITS)) == sorted([first, second])
    assert read(host, "branches", "main", "sub", "note.txt") == b"second"
    assert read(host, "branches", "feature%2Fx", "sub", "note.txt") == b"first"
    assert read(host, "tags", "v1.0", "sub", "note.txt") == b"first"
    assert read(host, "commits", second, "sub", "note.txt") == b"second"
    folder = walk(host, 1, "tags", "v1.0")
    assert names(host, folder) == ["sub"] and host.getattr(folder).kind == "dir"
    assert host.node(walk(host, folder, "sub")).parent == folder
    assert host.total_size() == 0 and host.entry_count() == 9 and host.getattr(BRANCHES).kind == "dir"


def test_versions_load_only_when_opened_and_unknown_names_fail(host, repository):
    _root, (first, _second) = repository
    host.getattr(walk(host, 1, "tags", "v1.0"))
    assert all(version.tree is None for version in host._versions)
    for bad in (("nope",), ("tags", "nope"), ("commits", "0" * 64), ("commits", "xyz"), ("tags", "v1.0", "nope")):
        with pytest.raises(DriverError) as caught:
            walk(host, 1, *bad)
        assert caught.value.reason == "not_found", bad
    assert "0" * 64 not in names(host, COMMITS)
    with pytest.raises(DriverError):
        host.readdir(99)
    with pytest.raises(DriverError):
        host.getattr(99)
    with pytest.raises(DriverError):
        host.readdir(walk(host, 1, "tags", "v1.0", "sub", "note.txt"))
    assert host.node(len(host._versions) << 32 | 99) is None
    del host._children[COMMITS][first]  # an older commit than the listed ones still opens by its full hash
    assert read(host, "commits", first, "sub", "note.txt") == b"first"


def test_folder_names_are_distinct_and_readable():
    assert history.folders(["Main", "main", "dev"], True) == ["Main~", "main~1", "dev"]
    assert history.folders(["Main", "main"], False) == ["Main", "main"]
    for name in ("a/b", "..", ".", "con", "COM1.txt", 'x:"<>|?*%~', "trailing ", "tab\tend"):
        folder = history.encode(name)
        assert "/" not in folder and folder not in (".", "..") and history.decode(folder) == name


ADAPTERS = [name for name in ("fuse3", "dokany", "projfs") if default_adapter(name) is not None]

# Reads from another process: a program that serves a mount must not open files of its own mount.
LOOK = """
import os, sys
root, commit = sys.argv[1], sys.argv[2]
print(sorted(os.listdir(root)))
print(sorted(os.listdir(os.path.join(root, "branches"))))
for parts in (("branches", "main"), ("branches", "feature%2Fx"), ("tags", "v1.0"), ("commits", commit)):
    with open(os.path.join(root, *parts, "sub", "note.txt"), "rb") as handle:
        print(handle.read().decode())
print(os.path.exists(os.path.join(root, "commits", "0" * 64)))
"""


@pytest.mark.skipif(not ADAPTERS, reason="needs a filesystem driver (Dokany, ProjFS or fuse3)")
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_all_versions_on_a_real_mount(adapter, repository, tmp_path, monkeypatch):
    root, (first, _second) = repository
    monkeypatch.chdir(tmp_path)
    point = tmp_path / "point"
    point.mkdir()
    manager = MountManager(default_adapter(adapter), wait=30)
    record = manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "all_versions": True})
    try:
        assert record["ref"] == "all versions" and record["commit"] == ""
        seen = subprocess.run([sys.executable, "-c", LOOK, str(point), first], capture_output=True, text=True, timeout=120)
        assert seen.returncode == 0, seen.stderr
        assert seen.stdout.split("\n")[:7] == ["['branches', 'commits', 'tags']", "['feature%2Fx', 'main']",
                                               "second", "first", "first", "first", "False"]
    finally:
        manager.unmount_all()
    with pytest.raises(DriverError):
        manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}, "all_versions": True, "mode": "overlay"})


def test_provenance_of_a_file_names_the_commit_of_its_folder(repository):  # noqa: F811
    root, commits = repository
    opened = storage.open_repository(root)
    cache = api.open_cache()
    engine = Engine(opened.objects, cache.partial_dir())
    try:
        host = HistoryHost(opened, ObjectService(cache, engine, "t"))
        branch = opened.current_branch()
        ino = host.lookup(host.lookup(host.lookup(1, "branches"), branch), "sub")
        found = host.provenance_of(host.lookup(ino, "note.txt"))
        assert found["commit"] == opened.branches()[branch] and found["file"] == "sub/note.txt"
    finally:
        engine.close()
        cache.close()

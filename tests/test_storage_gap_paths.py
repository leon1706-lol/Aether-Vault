"""CASStorage: tenant paths, the legacy commit/ref files and stats, plus sysres platform dispatch."""
import asyncio
import hashlib
import sys
import types

import pytest

from python.av_server.storage import CASStorage


@pytest.fixture
def store(tmp_path):
    return CASStorage(tmp_path / "data")


async def _stream(data):
    yield data


def test_object_paths_validate_hashes_and_tenants(store):
    data = b"payload"
    digest = hashlib.sha256(data).hexdigest()
    with pytest.raises(ValueError, match="64 lowercase"):
        store._object_path("xyz")
    with pytest.raises(ValueError, match="tenant id"):
        store._object_path(digest, "../evil")
    path = asyncio.run(store.store_object(digest, _stream(data), "tenant-a"))
    assert asyncio.run(store.store_object(digest, _stream(data), "tenant-a")) == path
    assert store.object_exists(digest, "tenant-a") and store.get_object_size(digest, "tenant-a") == len(data)
    assert store.get_object_path(digest, "tenant-b") is None
    with pytest.raises(ValueError, match="Hash mismatch"):
        asyncio.run(store.store_object("0" * 64, _stream(data)))
    assert not list(store.objects_dir.rglob("*.tmp.*"))


def test_commits_refs_and_stats_on_disk(store):
    assert store.get_commit("a" * 64) is None
    store.store_commit("a" * 64, {"k": 1})
    assert store.get_commit("a" * 64) == {"k": 1}
    assert store.get_ref("heads/main") is None
    store.update_ref("heads/main", "a" * 64)
    store.update_ref("tags/v1", "b" * 64)
    assert store.get_ref("heads/main") == "a" * 64
    assert store.list_refs() == {"heads/main": "a" * 64, "tags/v1": "b" * 64}
    with pytest.raises(ValueError, match="escapes"):
        store.update_ref("../outside", "c" * 64)
    digest = hashlib.sha256(b"x").hexdigest()
    asyncio.run(store.store_object(digest, _stream(b"x")))
    stats = store.get_storage_stats()
    assert stats["total_objects"] == 1 and stats["total_commits"] == 1 and stats["total_refs"] == 2


@pytest.mark.parametrize("bad", ["../x", "..\\x", "/etc/passwd", "a/b", "", "a" * 129, "a b", "a\x00b"])
def test_commit_ids_that_could_leave_the_commit_directory_are_rejected(store, bad):
    with pytest.raises(ValueError, match="commit id"):
        store.store_commit(bad, {"k": 1})
    assert store.get_commit(bad) is None


def test_contained_accepts_only_what_lies_inside_the_root(tmp_path):
    from python.av_server.storage import _contained

    root = tmp_path / "objects"
    with pytest.raises(ValueError, match="escapes"):
        _contained(root, root)  # a file is always below the root, never the root itself
    assert _contained(root, root / "ab" / "cd").name == "cd"
    with pytest.raises(ValueError, match="escapes"):
        _contained(root, tmp_path / "objects-evil" / "x")
    with pytest.raises(ValueError, match="escapes"):
        _contained(root, root / ".." / "elsewhere")


def test_posix_rss_dispatches_to_the_darwin_reader(monkeypatch):
    from python.av_engine import sysres

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sysres, "_darwin_rss_mb", lambda pid: 12.5)
    assert sysres._posix_current_rss_mb(1) == 12.5


@pytest.mark.skipif(sys.platform != "win32", reason="Windows memory API")
def test_windows_memory_queries_report_failure_as_none(monkeypatch):
    import ctypes

    from python.av_engine import sysres

    fake = types.SimpleNamespace(kernel32=types.SimpleNamespace(GlobalMemoryStatusEx=lambda ref: 0))
    monkeypatch.setattr(ctypes, "windll", fake)
    assert sysres._win_global_memory() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process snapshot")
def test_windows_descendants_is_empty_without_a_snapshot(monkeypatch):
    import ctypes

    from python.av_engine import sysres

    kernel32 = types.SimpleNamespace(
        CreateToolhelp32Snapshot=lambda *a: 0,
        Process32First=types.SimpleNamespace(), Process32Next=types.SimpleNamespace(),
    )
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel32))
    assert sysres._win_descendants(1) == []

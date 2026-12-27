"""The Dokany adapter's pure parts, on every platform."""
from __future__ import annotations

import time

import sys

import pytest

from av_driver.errors import DriverError
from av_driver.fs.adapters import windows as w
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_host import mount  # noqa: F401  (fixture)


def test_statuses_come_from_the_error_table():
    assert w.status_of(DriverError("not_found", "x")) == w.STATUS["STATUS_OBJECT_NAME_NOT_FOUND"]
    assert w.status_of(DriverError("read_only", "x")) == w.STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
    assert w.status_of(DriverError("integrity_failed", "x")) == w.STATUS["STATUS_FILE_CORRUPT_ERROR"]
    assert w.status_of(DriverError("switched_off", "x")) == w.STATUS["STATUS_ACCESS_DENIED"]
    assert w.status_of(DriverError("validation", "x")) == w.STATUS["STATUS_INVALID_PARAMETER"]
    assert w.status_of(RuntimeError("boom")) == w.STATUS["STATUS_UNSUCCESSFUL"] and w.STATUS["STATUS_SUCCESS"] == 0
    assert all(code < 0 for name, code in w.STATUS.items() if name != "STATUS_SUCCESS")


def test_times_and_paths():
    assert w.to_filetime(0) == 116_444_736_000_000_000
    assert w.parts_of("\\a\\b/c\\") == ["a", "b", "c"] and w.parts_of("\\") == []


def test_resolution_ignores_case_but_never_escapes(mount):  # noqa: F811
    host, _ = mount
    assert w.resolve(host, "\\") == ROOT
    assert w.resolve(host, "\\MODELS\\Deep\\B.TXT") == w.resolve(host, "/models/deep/b.txt")
    for bad in ("\\nope", "\\..", "\\models\\..\\README.md"):
        with pytest.raises(DriverError):
            w.resolve(host, bad)
    parent, leaf = w.split(host, "\\models\\x.bin")
    assert leaf == "x.bin" and parent == w.resolve(host, "models")
    with pytest.raises(DriverError):
        w.split(host, "\\")


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes.WINFUNCTYPE exists only on Windows")
def test_the_operation_table_has_every_callback_alive(mount):  # noqa: F811
    host, _ = mount
    operations, keep = w.operations_for(host, lambda: None)
    assert len(keep) == 18 and operations.ZwCreateFile and operations.FindFilesWithPattern is None


def test_projfs_draining_refuses_data_and_waits_until_windows_is_quiet(mount):  # noqa: F811
    from av_driver.fs.adapters import projfs

    host, _ = mount
    provider = projfs.Provider(host)
    assert provider.find("MODELS\\Deep\\B.TXT")[0] == provider.find("models\\deep\\b.txt")[0]
    assert provider.notify("models\\deep\\b.txt", projfs.NOTIFY_PRE_DELETE) == projfs.ACCESS_DENIED
    assert provider.notify("mine.txt", projfs.NOTIFY_PRE_DELETE) == 0 and not provider.added
    assert provider.notify("mine.txt", projfs.NOTIFY_NEW_FILE) == 0 and provider.added == {"mine.txt"}
    assert provider.drain(quiet=0.05, limit=5) and provider.draining
    with pytest.raises(DriverError):
        provider.read("README.md", 0, 1)

    def busy(_seconds):  # Windows keeps asking
        import time as _time

        provider.last_call = _time.monotonic()

    assert provider.drain(quiet=0.05, limit=0.05, sleep=busy) is False


def test_projfs_removes_only_paths_of_the_version_deepest_first():
    from av_driver.fs.adapters import projfs

    calls = []

    class System:
        def SetFileAttributesW(self, path, attributes):
            return 1

        def DeleteFileW(self, path):
            calls.append(("file", path))
            return 0 if path.endswith("dir") else 1

        def RemoveDirectoryW(self, path):
            calls.append(("dir", path))
            return 1

    projfs.remove_ours("R", ["dir", "dir\\a"], System())
    assert [kind for kind, _ in calls] == ["file", "file", "dir"] and calls[0][1].endswith("a") and calls[2][1].endswith("dir")


def test_projfs_does_not_stop_while_a_program_holds_an_unfetched_file():
    from av_driver.fs.adapters import projfs

    waited, removed = [], []

    def state(path):
        if not path.endswith("a"):
            return 0  # never touched: nothing on disk
        return projfs._DIRTY if len(waited) < 3 else projfs._TOMBSTONE  # the program closed the file, the removal worked

    assert projfs.clear("p", lambda: ["a", "gone"], lambda point, paths: removed.append(paths), state, waited.append) == 3
    assert waited == [0.01, 0.02, 0.03] and len(removed) == 4
    assert projfs.clear("p", lambda: [], lambda point, paths: None, state, waited.append) == 0
    assert [projfs.unfetched(s) for s in (0, 1, 3, 4, 8, 16, 5)] == [False, True, False, True, False, False, True]


def test_the_provenance_stream_of_a_file(mount):  # noqa: F811
    host, _ = mount
    plain = w.resolve(host, "\\models\\deep\\b.txt")
    assert w.resolve(host, "\\models\\deep\\b.txt::$DATA") == plain
    described = w.resolve(host, "\\models\\deep\\b.txt:av.provenance:$DATA")
    assert host.node(described).name == "b.txt.json" and described != plain
    for bad in ("\\models\\deep\\b.txt:other", "\\models:av.provenance"):
        with pytest.raises(DriverError):
            w.resolve(host, bad)


def test_dokany_is_told_again_about_a_read_that_still_waits():
    from av_driver.fs.adapters import windows as w

    told = []
    waiting = w.Waiting(told.append, every=0.02)
    with waiting.held("request"):
        for _ in range(500):
            if told:
                break
            time.sleep(0.01)
        waiting.tick(time.monotonic() - 1)  # a request that has only just arrived is left alone
    assert told and set(told) == {"request"}
    count = len(told)
    waiting.tick(time.monotonic() + 1)  # an ended request is never touched again
    for _ in range(500):
        if waiting._thread is None:
            break
        time.sleep(0.01)
    assert len(told) == count and waiting._thread is None


def test_without_the_dokany_call_reads_are_not_tracked():
    from av_driver.fs.adapters import windows as w

    waiting = w.Waiting(None)
    with waiting.held("request"):
        assert waiting._thread is None

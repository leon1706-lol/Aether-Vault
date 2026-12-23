"""The Dokany adapter's pure parts, on every platform."""
from __future__ import annotations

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

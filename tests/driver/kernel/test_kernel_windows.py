"""The client of the Windows filter, against a stand-in for `fltlib` (the filter itself is tested in a virtual machine)."""
from __future__ import annotations

import struct
import sys
import types

import pytest

from av_driver import kernel_windows
from av_driver.errors import DriverError


class Library:
    def __init__(self, connect=0, send=0):
        self.connect_result, self.send_result, self.sent = connect, send, []

    def FilterConnectCommunicationPort(self, port, *_):  # noqa: N802 - the library's name
        assert port == kernel_windows.PORT
        return self.connect_result

    def FilterSendMessage(self, handle, data, size, out, out_size, returned):  # noqa: N802
        self.sent.append(data.raw[:size])
        return self.send_result


def test_messages_have_the_header_the_filter_reads():
    packed = kernel_windows.message(kernel_windows.ADD, "\\Device\\a", "\\Device\\bü")
    version, command, source, target = struct.unpack_from("<IIHH", packed)
    assert (version, command, source, target) == (2, 2, 9, 10)
    assert packed[12:36] == bytes(24) and packed[36:].decode("utf-16-le") == "\\Device\\a\\Device\\bü"
    with pytest.raises(DriverError):
        kernel_windows.message(kernel_windows.ADD, "x" * (kernel_windows.PATH_CHARS + 1))


def test_no_filter_means_no_connection_and_nothing_happens():
    assert kernel_windows.Filter.connect(Library(connect=-2147024894)) is None
    if sys.platform != "win32":
        assert kernel_windows.Filter.connect() is None
    else:
        assert kernel_windows.Filter.connect() is None  # the filter is not installed on a test computer


def test_every_copy_is_offered_and_a_refusal_keeps_the_others(caplog):
    library = Library()
    connection = kernel_windows.Filter.connect(library)
    assert connection is not None
    name = {"M:": "\\Device\\Dok\\m\\", "c1": "\\Device\\Vol\\c1", "c2": "\\Device\\Vol\\c2"}.__getitem__
    who = lambda copy: copy.encode().ljust(24, b".")  # noqa: E731
    assert kernel_windows.offer(connection, "M:", [("a/b", "c1", 1), ("c", "c2", 2)], name, who) == 2
    assert library.sent[0][12:36] == who("c1")
    assert library.sent[0][36:].decode("utf-16-le").startswith("\\Device\\Dok\\m\\a\\b\\Device\\Vol\\c1")
    library.send_result = -2147024891
    assert kernel_windows.offer(connection, "M:", [("c", "c2", 2)], name, who) == 0 and "kernel filter" in caplog.text
    connection.handle = None
    connection.close()


def test_nt_path_asks_windows(tmp_path):
    if sys.platform == "win32":
        (tmp_path / "f").write_bytes(b"x")
        assert kernel_windows.nt_path(str(tmp_path / "f")).startswith("\\Device\\")
        with pytest.raises(DriverError):
            kernel_windows.nt_path(str(tmp_path / "absent"))
    stub = types.SimpleNamespace(CreateFileW=lambda *a: 5, GetFinalPathNameByHandleW=lambda *a: 0, CloseHandle=lambda h: 1)
    stub.CreateFileW = _function(lambda *a: 5)
    with pytest.raises(DriverError):
        kernel_windows.nt_path("x", stub)


def _function(body):
    def call(*args):
        return body(*args)

    return call


def test_a_copy_is_named_by_its_file_identity(tmp_path):
    if sys.platform == "win32":
        (tmp_path / "f").write_bytes(b"x")
        (tmp_path / "g").write_bytes(b"x")
        one = kernel_windows.file_identity(str(tmp_path / "f"))
        assert len(one) == 24 and one != kernel_windows.file_identity(str(tmp_path / "g"))
        with pytest.raises(DriverError):
            kernel_windows.file_identity(str(tmp_path / "absent"))
    stub = types.SimpleNamespace(CreateFileW=_function(lambda *a: 5), GetFileInformationByHandleEx=lambda *a: 0,
                                 CloseHandle=lambda h: 1)
    with pytest.raises(DriverError):
        kernel_windows.file_identity("x", stub)
    stub.GetFileInformationByHandleEx = lambda *a: 1
    assert kernel_windows.file_identity("x", stub) == bytes(24)


def test_a_complete_mount_offers_its_files_only_when_the_filter_is_there(monkeypatch):
    from av_driver.fs import manager as manager_mod

    offered: list = []
    closed: list = []
    connection = types.SimpleNamespace(close=lambda: closed.append("filter"))
    monkeypatch.setattr(manager_mod.kernel_windows.Filter, "connect", classmethod(lambda cls: None))
    mounted = types.SimpleNamespace(record={"id": "m", "path": "M:"}, host=object(), on_close=lambda: closed.append("own"))
    manager_mod.MountManager._kernel_filter(None, mounted)
    assert not offered
    monkeypatch.setattr(manager_mod.kernel_windows.Filter, "connect", classmethod(lambda cls: connection))
    monkeypatch.setattr(manager_mod.KernelAdapter, "_copies", lambda self, host, pin: [("f", "copy", 1)])
    monkeypatch.setattr(manager_mod.kernel_windows, "offer", lambda *a: offered.append(a))
    manager_mod.MountManager._kernel_filter(None, mounted)
    mounted.on_close()
    assert offered and closed == ["filter", "own"]
    monkeypatch.setattr(manager_mod.KernelAdapter, "_copies", _function(lambda *a: (_ for _ in ()).throw(DriverError("mount_failed", "no"))))
    manager_mod.MountManager._kernel_filter(None, mounted)

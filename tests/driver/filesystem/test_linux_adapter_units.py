"""The Linux adapter's translation layer, run against a stand-in `mfusepy` so it is covered on every platform."""
from __future__ import annotations

import errno
import stat
import sys
import types

import pytest

from av_driver.errors import DriverError
from av_driver.fs.adapters import default_adapter, linux
from av_driver.fs.tree import ROOT
from tests.driver.filesystem.test_host import entry, mount  # noqa: F401  (fixture)


class FuseOSError(OSError):
    def __init__(self, code):
        super().__init__(code, "fuse")
        self.errno = code


@pytest.fixture
def ops(mount, monkeypatch):  # noqa: F811
    stub = types.ModuleType("mfusepy")
    stub.Operations = object
    stub.FuseOSError = FuseOSError
    monkeypatch.setitem(sys.modules, "mfusepy", stub)
    host, source = mount
    return linux.build_operations(host), host


def test_errno_mapping():
    assert linux.errno_of(DriverError("not_found", "x")) == errno.ENOENT
    assert linux.errno_of(DriverError("read_only", "x")) == errno.EROFS
    assert linux.errno_of(DriverError("integrity_failed", "x")) == errno.EIO
    assert linux.errno_of(DriverError("switched_off", "x")) == errno.ENOTCONN
    assert linux.errno_of(DriverError("mount_failed", "x")) == errno.ENOTCONN
    assert linux.errno_of(DriverError("validation", "x")) == errno.EIO
    assert linux.errno_of(RuntimeError("boom")) == errno.EIO


def test_paths_resolve_only_through_the_tree(ops):
    _, host = ops
    assert linux.resolve(host, "/") == ROOT
    assert linux.resolve(host, "/models/deep/b.txt") == linux.resolve(host, "models//deep/b.txt")
    for bad in ("/..", "/models/../README.md", "/missing"):
        with pytest.raises(DriverError):
            linux.resolve(host, bad)


def test_callbacks(ops):
    operations, host = ops
    attrs = operations.getattr("/models/a.bin")
    assert attrs["st_size"] == 2507 and attrs["st_mode"] & 0o170000 == 0o100000 and attrs["st_mtime"] == int(1_700_000_000.0 * 1e9)
    assert operations.getattr("/")["st_mode"] & 0o170000 == 0o040000
    dots, rest = list(operations.readdir("/"))[:2], list(operations.readdir("/"))[2:]
    assert dots == [".", ".."] and [(name, stat.S_ISDIR(attrs["st_mode"]), offset) for name, attrs, offset in rest] == [
        ("README.md", False, 0), ("empty", False, 0), ("models", True, 0)]
    handle = operations.open("/README.md", 0)
    assert operations.read("/README.md", 5, 6, handle) == b"world"
    assert operations.release("/README.md", handle) == 0 and host.open_count() == 0
    assert operations.statfs("/")["f_files"] == len(host.tree)
    with pytest.raises(FuseOSError) as caught:
        operations.getattr("/nope")
    assert caught.value.errno == errno.ENOENT
    with pytest.raises(FuseOSError) as caught:
        operations.open("/README.md", 0o1)
    assert caught.value.errno == errno.EROFS
    with pytest.raises(FuseOSError) as caught:
        list(operations.readdir("/nope"))
    assert caught.value.errno == errno.ENOENT
    for call in (lambda: operations.write("/x", b"d", 0, 1), lambda: operations.create("/x", 0o644), lambda: operations.mkdir("/x", 0o755),
                 lambda: operations.unlink("/README.md"), lambda: operations.rmdir("/models"), lambda: operations.rename("/README.md", "/y"),
                 lambda: operations.truncate("/README.md", 0), lambda: operations.chmod("/README.md", 0o777), lambda: operations.fsync("/README.md", 0, 1),
                 lambda: operations.chown("/x", 1, 1), lambda: operations.symlink("/x", "/y"), lambda: operations.link("/x", "/y"),
                 lambda: operations.mknod("/x", 0, 0), lambda: operations.setxattr("/x", "n", b"v", 0), lambda: operations.removexattr("/x", "n")):
        with pytest.raises(FuseOSError) as caught:
            call()
        assert caught.value.errno == errno.EROFS
    assert operations.flush("/README.md", 1) is None and operations.utimens("/README.md", None) is None
    with pytest.raises(FuseOSError) as caught:  # an error that is already a FuseOSError passes through unchanged
        operations._wrap(lambda: (_ for _ in ()).throw(FuseOSError(errno.EPERM)))
    assert caught.value.errno == errno.EPERM


def test_adapter_discovery(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("av_driver.fs.adapters.windows.DokanAdapter.available", lambda self: False)
    assert default_adapter() is None
    monkeypatch.setattr("av_driver.fs.adapters.windows.DokanAdapter.available", lambda self: True)
    assert default_adapter().name == "dokany" and default_adapter("fuse3") is None
    monkeypatch.setattr(sys, "platform", "freebsd")
    assert default_adapter() is None
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(linux.FuseAdapter, "available", lambda self: True)
    assert default_adapter().name == "fuse3" and default_adapter("fuse3").name == "fuse3" and default_adapter("dokany") is None
    monkeypatch.setattr(linux.FuseAdapter, "available", lambda self: False)
    assert default_adapter() is None
    monkeypatch.setattr(sys, "modules", {**sys.modules, "mfusepy": None})
    assert linux.FuseAdapter().available() is False


def test_the_origin_of_a_file_is_an_extended_attribute(ops, monkeypatch):
    operations, host = ops
    monkeypatch.setattr(host, "provenance_of", lambda ino: {"commit": "c" * 64, "object": "o" * 64}, raising=False)
    assert "user.av.object" in operations.listxattr("/README.md") and operations.listxattr("/") == []
    assert operations.getxattr("/README.md", "user.av.commit", 2) == b"c" * 62


@pytest.mark.parametrize("host, kept", [({}, True), ({"every_open": True}, False), ({"writable": True}, False)])
def test_the_kernel_keeps_pages_only_where_content_cannot_change(host, kept):
    assert linux.cache_options(types.SimpleNamespace(**host)) == ({"auto_cache": True} if kept else {})


def test_a_writable_fuse_t_mount_keeps_no_attributes():
    writable, read_only = types.SimpleNamespace(writable=True), types.SimpleNamespace()
    assert linux.cache_options(writable, "/usr/local/lib/libfuse-t.dylib") == {"noattrcache": True}
    assert linux.cache_options(read_only, "/usr/local/lib/libfuse-t.dylib") == {"auto_cache": True}
    assert linux.cache_options(writable, "/usr/local/lib/libfuse.2.dylib") == {}  # macFUSE refuses options it does not know


def test_with_every_compiled_entry_taken_the_mount_answers_in_python(monkeypatch):
    import ctypes
    import types

    from av_driver.fs.adapters import linux

    read_type = ctypes.CFUNCTYPE(ctypes.c_int)

    class Table(ctypes.Structure):
        _fields_ = [("read", read_type)]

    closed = []
    monkeypatch.setattr(linux.fastpath, "FastPath", lambda host, module, original: types.SimpleNamespace(
        mount=1, close=lambda: closed.append(original)))
    table = Table(read_type(lambda: 0))
    mfusepy = types.SimpleNamespace(fuse_main_real=lambda *a: 0, fuse_file_info=types.SimpleNamespace(fh=types.SimpleNamespace(offset=8)))
    host = types.SimpleNamespace(passthrough=None, fast=None)
    before = ctypes.cast(table.read, ctypes.c_void_p).value
    kept = linux.with_compiled_reads(mfusepy, host, types.SimpleNamespace(fuse_read_address=lambda _mount, _offset: 0))
    mfusepy.fuse_main_real(0, None, types.SimpleNamespace(contents=table), 0, None)
    assert host.fast is None and closed == [before] and kept == []
    assert ctypes.cast(table.read, ctypes.c_void_p).value == before


def test_another_fuse_version_keeps_the_python_callbacks():
    keep: list = []
    linux.with_compiled_metadata(types.SimpleNamespace(fuse_version_major=9), None, None, None, keep)  # nothing is touched
    assert keep == []

"""FUSE passthrough: which opens are handed to the kernel, with a stand-in for the kernel call, and live where it is allowed."""
from __future__ import annotations

import ctypes
import errno
import gc
import hashlib
import os
import struct
import subprocess
import sys
import types
import weakref

import pytest

from av_driver.errors import DriverError
from av_driver.fs import passthrough
from av_driver.fs.adapters import linux
from av_driver.fs.host import MountHost
from av_driver.fs.adapters import default_adapter
from av_driver.fs.manager import MountManager

from av_driver.fs.tree import ROOT

from .test_fastpath import mounted  # noqa: F401
from .test_history import repository, run  # noqa: F401


class Kernel:
    def __init__(self, refuse: bool = False, refuse_close: bool = False) -> None:
        self.refuse, self.refuse_close = refuse, refuse_close
        self.calls: list[tuple[int, int]] = []

    def __call__(self, device: int, request: int, argument: bytes) -> int:
        self.calls.append((request, struct.unpack_from("I", argument)[0]))
        if (request == passthrough.OPEN and self.refuse) or (request == passthrough.CLOSE and self.refuse_close):
            raise OSError(40, "too many levels")
        return 7 if request == passthrough.OPEN else 0


def closes(kernel: Kernel) -> int:
    return sum(1 for request, _ in kernel.calls if request == passthrough.CLOSE)


def test_a_cached_file_is_handed_over_and_every_open_of_it_the_same_way(mounted):  # noqa: F811
    host = mounted.host
    node = host.lookup(ROOT, "data.bin")
    kernel = Kernel()
    over = passthrough.Passthrough(host, kernel)

    first = host.open(node)
    assert over.opened(first) == 0 and not kernel.calls  # no device yet: the kernel did not accept passthrough
    over.closed(first)
    over.device = 3
    assert over.opened(first) == 0  # not cached yet: the ordinary way
    host.read(first, 0, host.getattr(node).size)
    second = host.open(node)
    assert over.opened(second) == 0 and not kernel.calls  # one open of it asks the Driver, so all do
    over.closed(second)
    over.closed(first)

    third, fourth = host.open(node), host.open(node)
    assert over.opened(third) == 7 and over.opened(fourth) == 7
    assert [request for request, _ in kernel.calls] == [passthrough.OPEN]  # one backing file for both
    assert ("data.bin", 0, len(mounted.content)) in mounted.noted  # listed in full: the kernel's reads are not seen

    held = over._handed[node][1]
    over.closed(third)
    assert closes(kernel) == 0
    over.closed(fourth)
    assert closes(kernel) == 1 and not over._handed and held is not None
    over.closed(fourth)  # twice does nothing
    over.closed(999)


def test_an_open_is_refused_when_the_right_to_read_ended(mounted, monkeypatch):  # noqa: F811
    host = mounted.host
    node = host.lookup(ROOT, "data.bin")
    over = passthrough.Passthrough(host, Kernel())
    over.device = 3
    handle = host.open(node)
    host.read(handle, 0, host.getattr(node).size)
    assert over.opened(handle) == 7
    monkeypatch.setattr(host.service.cache, "may_read", lambda scope, digest: False)
    with pytest.raises(DriverError, match="may not be read"):
        over.opened(host.open(node))
    over.close()
    assert not over._handed and not over._handles


@pytest.mark.parametrize("refuse_close", [False, True])
def test_a_kernel_that_refuses_leaves_the_ordinary_way(mounted, refuse_close):  # noqa: F811
    host = mounted.host
    node = host.lookup(ROOT, "data.bin")
    handle = host.open(node)
    host.read(handle, 0, host.getattr(node).size)
    kernel = Kernel(refuse=not refuse_close, refuse_close=refuse_close)
    over = passthrough.Passthrough(host, kernel)
    over.device = 3
    if refuse_close:
        assert over.opened(handle) == 7
        over.closed(handle)  # the mount is gone: nothing to tell
    else:
        assert over.opened(handle) == 0 and over.device is None
        assert over.opened(host.open(node)) == 0 and len(kernel.calls) == 1  # not asked again
    assert not over._handed


def test_folders_and_unknown_handles_are_never_handed_over(mounted):  # noqa: F811
    over = passthrough.Passthrough(mounted.host, Kernel())
    over.device = 3
    assert over.opened(12345) == 0
    mounted.host.handed_over(12345)  # nothing to list


def test_a_handed_over_file_is_noted_for_learned_loading(mounted):  # noqa: F811
    host, noted = mounted.host, []
    host.trace = types.SimpleNamespace(note=lambda entry, offset: noted.append((entry.path, offset)))
    host.handed_over(host.open(host.lookup(ROOT, "data.bin")))
    assert noted == [("data.bin", 0)]


def test_the_open_callback_names_the_backing_file_or_fails_the_open():
    """The wrapped `open` of the table `mfusepy` hands to libfuse, called as libfuse calls it."""

    class Info(ctypes.Structure):
        _fields_ = [("fh", ctypes.c_uint64), ("backing_id", ctypes.c_int32)]

    kind = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(Info))

    class Table(ctypes.Structure):
        _fields_ = [("open", kind)]

    def python_open(path: bytes, info) -> int:
        if path == b"/missing":
            return -2
        info.contents.fh = 5
        return 0

    answers: list[object] = [9, 0, DriverError("access_denied", "no")]
    released: list[int] = []

    def opened(handle: int) -> int:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return int(answer)  # type: ignore[call-overload]

    host = types.SimpleNamespace(passthrough=types.SimpleNamespace(opened=opened), release=released.append)
    fake = types.SimpleNamespace(fuse_main_real=lambda *args: 0)
    keep = linux.with_compiled_reads(fake, host, None)
    class Python:
        __call__ = staticmethod(python_open)

    first = Python()
    alive = weakref.ref(first)
    table = Table(open=kind(first))
    del first
    fake.fuse_main_real(0, None, ctypes.pointer(table), 0, None)
    gc.collect()
    assert keep and alive() is not None  # the replaced callback is still called, so it must not be freed
    info = Info()
    assert table.open(b"/a", ctypes.byref(info)) == 0 and info.backing_id == 9
    info = Info()
    assert table.open(b"/a", ctypes.byref(info)) == 0 and info.backing_id == 0
    assert table.open(b"/a", ctypes.byref(info)) == -errno.EACCES and released == [5]
    assert table.open(b"/missing", ctypes.byref(info)) == -2 and not answers


LIVE = """
import hashlib, mmap, os, sys
path = sys.argv[1]
with open(path, "rb") as one:
    first = one.read()
with open(path, "rb") as one, open(path, "rb") as two:  # both at once, the same way
    one.seek(1000)
    a = one.read(100)
    with mmap.mmap(two.fileno(), 0, prot=mmap.PROT_READ) as mapped:
        b = mapped[1000:1100]
assert a == b == first[1000:1100]
print(hashlib.sha256(first).hexdigest())
"""


@pytest.mark.skipif(sys.platform != "linux" or default_adapter("fuse3") is None, reason="needs FUSE")
def test_the_kernel_reads_a_cached_file_itself(repository, tmp_path, monkeypatch):  # noqa: F811
    root, _ = repository
    monkeypatch.setenv("AV_DRIVER_PASSTHROUGH", "1")
    content = os.urandom(3_000_000)
    (root / "live.bin").write_bytes(content)
    run("add", "live.bin")
    run("commit", "-m", "live", "--no-upload")
    point = tmp_path / "point"
    point.mkdir()
    manager = MountManager(default_adapter("fuse3"), wait=30)
    manager.mount({"path": str(point), "repo": {"kind": "local", "root": str(root)}})
    try:
        host: MountHost = manager._find(str(point)).host

        def look() -> str:
            return subprocess.run([sys.executable, "-c", LIVE, str(point / "live.bin")], check=True, capture_output=True, text=True,
                                  timeout=60).stdout.strip()

        assert look() == hashlib.sha256(content).hexdigest()  # hydrated the ordinary way
        served = host.served
        assert look() == hashlib.sha256(content).hexdigest()
        if host.passthrough.device is None:
            pytest.skip("not allowed here (no CAP_SYS_ADMIN), a stacked filesystem under the cache, or an older kernel")
        assert host.served == served  # the second time the Driver was not asked
    finally:
        manager.unmount(str(point))

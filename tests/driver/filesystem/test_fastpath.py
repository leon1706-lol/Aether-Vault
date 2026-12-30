"""The compiled read path gives the same bytes as Python, only for verified pieces of plain files, and only for a short while."""
from __future__ import annotations

import ctypes
import os
import random
import sys
import threading
import types

import pytest

import av_driver
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.core import safemode
from av_driver.errors import DriverError
from av_driver.fs import fastpath
from av_driver.fs.host import MountHost
from av_driver.io.engine import Engine
from av_driver.rules import fastpath as rule
from av_sdk import storage

from .test_history import repository  # noqa: F401

native = pytest.importorskip("av_driver._core", reason="the compiled read path was not built here")


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)  # these tests are about the compiled core


def test_the_compiled_plan_is_the_rule():
    pick = random.Random(7)
    for _ in range(3000):
        pieces, at = [], 0
        for _n in range(pick.randrange(0, 6)):
            at += pick.choice((0, 0, 1, 5))  # a gap: a piece that is not armed
            count = pick.randrange(1, 9)
            pieces.append((at, count))
            at += count
        size = at + pick.randrange(0, 4)
        offset, length = pick.randrange(0, size + 3), pick.randrange(0, size + 3)
        got = native.plan(pieces, size, offset, length)
        assert (None if got is None else [tuple(s) for s in got]) == rule.covered(pieces, size, offset, length)


def test_who_may_be_armed():
    good = dict(writable=False, strict=False, verify_always=False, safe_mode=False, plain_file=True, active=True)
    assert rule.may_arm(**good)
    for name in ("writable", "strict", "verify_always", "safe_mode"):
        assert not rule.may_arm(**{**good, name: True})
    for name in ("plain_file", "active"):
        assert not rule.may_arm(**{**good, name: False})
    assert not rule.expired(rule.SECONDS - 0.01) and rule.expired(rule.SECONDS)


def test_the_module_serves_armed_pieces_only(tmp_path):
    first, second = tmp_path / "ä first", tmp_path / "second"
    first.write_bytes(b"0123456789")
    second.write_bytes(b"abcdefghij")
    mount = native.mount()
    try:
        assert native.read(mount, 1, 0, 4) is None
        assert native.arm(mount, 1, 25, 10, 10, str(second), 60.0)
        assert native.read(mount, 1, 0, 4) is None and native.read(mount, 1, 12, 4) == b"cdef"
        assert native.arm(mount, 1, 25, 0, 10, str(first), 60.0)
        assert native.arm(mount, 1, 25, 0, 10, str(first), 60.0)  # again: nothing changes
        assert not native.arm(mount, 1, 25, 5, 10, str(first), 60.0)  # over both
        assert not native.arm(mount, 1, 25, 15, 10, str(first), 60.0)  # over the one before it
        assert not native.arm(mount, 1, 25, 20, 9, str(first), 60.0)  # past the end of the file
        assert not native.arm(mount, 1, 25, 20, 0, str(first), 60.0)
        assert not native.arm(mount, 1, 25, 20, 5, str(tmp_path / "gone"), 60.0)
        assert native.read(mount, 1, 8, 4) == b"89ab"
        assert native.read(mount, 1, 18, 9) is None  # nothing armed past byte 20
        assert native.read(mount, 1, 25, 4) == b"" and native.read(mount, 1, 3, 0) == b""
        ranges, served, reads = native.drain(mount, 1)
        assert ranges == [(12, 4), (8, 4)] and served == 8 and reads == 2
        assert native.read(mount, 1, 0, 2) == b"01" and native.read(mount, 1, 2, 2) == b"23"
        assert native.drain(mount, 1, True) == ([(0, 4)], 4, 2)
        assert native.read(mount, 1, 0, 2) is None and native.drain(mount, 1) == ([], 0, 0)

        assert native.arm(mount, 2, 20, 0, 20, str(first), 60.0)  # the file is shorter than it was said to be
        assert native.read(mount, 2, 8, 4) is None
        assert native.arm(mount, 3, 10, 0, 10, str(first), 0.0)  # over at once
        assert native.read(mount, 3, 0, 4) is None
    finally:
        native.unmount(mount)
    assert native.read(mount, 1, 0, 1) is None and native.drain(mount, 1) == ([], 0, 0)
    assert not native.arm(mount, 1, 10, 0, 10, str(first), 60.0)
    assert bool(native.dokan_read_address()) is (sys.platform == "win32")


def test_a_full_list_of_ranges_sends_the_read_to_python(tmp_path):
    held = tmp_path / "held"
    held.write_bytes(bytes(20_000))
    mount = native.mount()
    try:
        assert native.arm(mount, 1, 20_000, 0, 20_000, str(held), 60.0)
        for n in range(4096):
            assert native.read(mount, 1, n * 2, 1) == b"\0"  # every read on its own, none joins the one before
        assert native.read(mount, 1, 10_000, 1) is None
        assert len(native.drain(mount, 1)[0]) == 4096
        assert native.read(mount, 1, 10_000, 1) == b"\0"
    finally:
        native.unmount(mount)


@pytest.fixture
def mounted(repository, tmp_path):  # noqa: F811
    root, _ = repository
    content = os.urandom(300_000)
    (root / "data.bin").write_bytes(content)
    from tests.driver.filesystem.test_history import run

    run("add", ".")
    run("commit", "-m", "data", "--no-upload")
    opened = storage.open_repository(root)
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 30)
    engine = Engine(opened.objects, cache.partial_dir(), workers=2, inflight_bytes=1 << 26)
    host = MountHost(opened.resolve("HEAD"), ObjectService(cache, engine, "test", MemoryCache(1 << 20)))
    clock = types.SimpleNamespace(now=100.0)
    host.fast = fastpath.FastPath(host, native, clock=lambda: clock.now)
    noted, seen = [], []
    host.receipt = types.SimpleNamespace(note=lambda commit, entry, offset, length: noted.append((entry.path, offset, length)))
    host.readahead = types.SimpleNamespace(observe=lambda entry, offset, length: seen.append((offset, length)))
    yield types.SimpleNamespace(host=host, content=content, clock=clock, noted=noted, seen=seen, cache=cache)
    host.fast.close()
    engine.close()
    cache.close()


def python_read(m, context, handle, offset, length):
    """What an adapter does when the compiled side cannot answer."""
    m.host.fast.before(context)
    data = m.host.read(handle, offset, length)
    m.host.fast.after(context, handle, offset, len(data))
    return data


def test_after_one_read_the_piece_is_served_without_python(mounted):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    fast = host.fast
    assert native.read(fast.mount, 9, 0, 100) is None
    assert python_read(mounted, 9, handle, 0, 100) == mounted.content[:100]
    assert python_read(mounted, 9, handle, 500, 10) == mounted.content[500:510]  # armed already: nothing is added
    assert native.read(fast.mount, 9, 1000, 2000) == mounted.content[1000:3000]
    assert native.read(fast.mount, 9, 299_990, 100) == mounted.content[299_990:]
    served = host.served
    fast.before(9)
    assert host.served == served + 2000 + 10
    assert ("data.bin", 1000, 2000) in mounted.noted and (299_990, 10) in mounted.seen
    host.release(handle)
    assert native.read(fast.mount, 9, 0, 1) is not None  # until the adapter drops it at the close
    fast.drop(9)
    fast.drop(9)
    assert native.read(fast.mount, 9, 0, 1) is None


def test_an_arming_ends_and_is_checked_again(mounted):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    python_read(mounted, 1, handle, 0, 10)
    mounted.clock.now += rule.SECONDS
    host.fast.before(1)
    assert native.read(host.fast.mount, 1, 0, 10) is None
    assert python_read(mounted, 1, handle, 0, 10) == mounted.content[:10]
    assert native.read(host.fast.mount, 1, 0, 10) == mounted.content[:10]


def test_nothing_is_armed_where_every_read_has_to_be_checked(mounted, monkeypatch):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    entry = host.fast_entry(handle)
    assert entry is not None and host.fast_entry(999) is None
    monkeypatch.setattr(safemode, "active", lambda: True)
    assert host.fast_entry(handle) is None
    monkeypatch.undo()
    host.every_open = True
    assert host.fast_entry(handle) is None
    host.every_open = False
    mounted.cache.verify = "always"
    python_read(mounted, 1, handle, 0, 10)
    assert native.read(host.fast.mount, 1, 0, 10) is None
    mounted.cache.verify = "session"
    assert list(host.fast_pieces(entry, 0, 10, {0}, 8)) == []
    assert list(host.fast_pieces(entry, 0, 10, set(), 0)) == []
    assert list(host.fast_pieces(entry, len(mounted.content), 10, set(), 8)) == []
    host.fast_account(999, [(0, 1)])  # a file that is closed already: nothing to add to


def test_unmounting_ends_the_compiled_path_too(mounted):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    python_read(mounted, 1, handle, 0, 10)
    host.unmount()
    assert native.read(host.fast.mount, 1, 0, 10) is None
    with pytest.raises(DriverError):
        python_read(mounted, 1, handle, 0, 10)
    host.fast.after(1, handle, 0, 10)  # a read that was still running arms nothing afterwards
    assert native.read(host.fast.mount, 1, 0, 10) is None


def test_a_piece_that_cannot_be_armed_keeps_no_lease(mounted, monkeypatch):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    closed = []
    lease = types.SimpleNamespace(path="no/such/file", close=lambda: closed.append(1))
    monkeypatch.setattr(host, "fast_pieces", lambda *a: iter([(0, 10, lease)]))
    host.fast.after(1, handle, 0, 10)
    assert closed == [1] and native.read(host.fast.mount, 1, 0, 1) is None


def test_it_can_be_switched_off(monkeypatch):
    assert fastpath.native() is native
    monkeypatch.setenv("AV_DRIVER_FASTREAD", "off")
    assert fastpath.native() is None
    monkeypatch.delenv("AV_DRIVER_FASTREAD")
    monkeypatch.delattr(av_driver, "_core")
    monkeypatch.setitem(sys.modules, "av_driver._core", None)
    assert fastpath.native() is None


@pytest.mark.skipif(sys.platform != "win32", reason="the Dokany callback exists on Windows only")
def test_the_dokany_callback_answers_and_falls_back(tmp_path):
    """Called as Dokany calls it, with no driver: what is armed is copied, everything else goes to Python."""
    held = tmp_path / "held"
    held.write_bytes(b"0123456789")

    class Options(ctypes.Structure):
        _fields_ = [("version", ctypes.c_ushort), ("single", ctypes.c_ubyte), ("options", ctypes.c_uint32), ("mount", ctypes.c_uint64)]

    class Info(ctypes.Structure):
        _fields_ = [("context", ctypes.c_uint64), ("dokan", ctypes.c_uint64), ("options", ctypes.POINTER(Options))]

    kind = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                              ctypes.c_longlong, ctypes.POINTER(Info))
    asked = []

    def python(name, buffer, length, done, offset, info):
        asked.append((offset, length))
        done[0] = 0
        return 7

    fallback = kind(python)
    mount = native.mount(ctypes.cast(fallback, ctypes.c_void_p).value)
    call = kind(native.dokan_read_address())
    options = Options(mount=mount)
    info = Info(context=5, options=ctypes.pointer(options))
    buffer, done = ctypes.create_string_buffer(16), ctypes.c_ulong()
    try:
        assert native.arm(mount, 5, 10, 0, 10, str(held), 60.0)
        assert call("f", buffer, 4, ctypes.byref(done), 3, ctypes.byref(info)) == 0
        assert buffer.raw[:done.value] == b"3456" and not asked
        info.context = 6  # a file with nothing armed
        assert call("f", buffer, 4, ctypes.byref(done), 3, ctypes.byref(info)) == 7
        assert call("f", buffer, 4, ctypes.byref(done), -1, ctypes.byref(info)) == 7 and asked == [(3, 4), (-1, 4)]
    finally:
        native.unmount(mount)
    assert call("f", buffer, 4, ctypes.byref(done), 0, ctypes.byref(info)) != 0  # the mount is gone


@pytest.mark.skipif(sys.platform == "win32", reason="FUSE is for Linux and macOS")
def test_the_fuse_callback_answers_and_falls_back(tmp_path):
    held = tmp_path / "held"
    held.write_bytes(b"0123456789")
    kind = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int64, ctypes.c_void_p)
    asked = []

    def python(path, buffer, size, offset, info):
        asked.append((offset, size))
        return -5

    fallback = kind(python)
    mount = native.mount(ctypes.cast(fallback, ctypes.c_void_p).value)
    info = ctypes.create_string_buffer(64)
    ctypes.c_uint64.from_buffer(info, 16).value = 9  # the open file's number, where `struct fuse_file_info` keeps it
    call = kind(native.fuse_read_address(mount, 16))
    buffer = ctypes.create_string_buffer(16)
    try:
        assert native.arm(mount, 9, 10, 0, 10, str(held), 60.0)
        assert call(b"/f", buffer, 4, 3, info) == 4 and buffer.raw[:4] == b"3456" and not asked
        assert call(b"/f", buffer, 4, 20, info) == 0  # past the end
        assert call(b"/f", buffer, 4, -1, info) == -5 and asked == [(-1, 4)]
    finally:
        native.unmount(mount)
    assert call(b"/f", buffer, 4, 0, info) == -107  # the mount is gone


@pytest.mark.skipif(sys.platform == "win32", reason="FUSE is for Linux and macOS")
def test_only_so_many_mounts_get_an_entry_point():
    mounts = [native.mount() for _ in range(65)]
    try:
        given = [native.fuse_read_address(m, 16) for m in mounts]
        assert given[-1] == 0 and len({g for g in given if g}) == 64
        native.unmount(mounts[0])
        assert native.fuse_read_address(mounts[-1], 16)  # the freed one
    finally:
        for mount in mounts:
            native.unmount(mount)


def test_reads_on_many_threads_while_pieces_are_dropped_and_the_mount_ends(mounted):
    """What the thread sanitizer looks at: compiled reads against hydration, release and unmount."""
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    wrong, stop = [], threading.Event()

    def reader():
        while not stop.is_set():
            got = native.read(host.fast.mount, 1, 1000, 500)
            if got is not None and got != mounted.content[1000:1500]:
                wrong.append(got)

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for thread in threads:
        thread.start()
    try:
        for _ in range(200):
            python_read(mounted, 1, handle, 0, 10)  # arms the piece again
            host.fast.drop(1)
        python_read(mounted, 1, handle, 0, 10)
        host.unmount()
    finally:
        stop.set()
        for thread in threads:
            thread.join(20)
    assert not wrong and native.read(host.fast.mount, 1, 0, 10) is None

def test_the_pieces_after_a_read_are_asked_for_too(mounted, monkeypatch):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    asked = []
    monkeypatch.setattr(host, "fast_pieces", lambda entry, offset, length, have, room: asked.append((offset, length)) or iter([]))
    host.fast.after(3, handle, 100, 10)  # a reader in order is then answered without Python up to here
    assert asked == [(100, 10 + fastpath.AHEAD)] and fastpath.AHEAD >= 1 << 20



def test_pieces_read_without_python_still_count_as_hits(mounted):
    host = mounted.host
    handle = host.open(host.lookup(1, "data.bin"))
    python_read(mounted, 9, handle, 0, 100)
    counted = host.service.hits + host.service.misses
    native.read(host.fast.mount, 9, 200, 100)
    host.fast.before(9)
    assert host.service.hits + host.service.misses == counted  # the same piece, asked of Python already
    host.fast._armed[9].counted.clear()
    native.read(host.fast.mount, 9, 200, 100)
    host.fast.before(9)
    native.read(host.fast.mount, 9, 300, 100)
    host.fast.before(9)
    assert host.service.hits + host.service.misses == counted + 1
    assert fastpath.touched({0: 10, 10: 10}, 9, 2) == [0, 10] and fastpath.touched({0: 10}, 10, 5) == []

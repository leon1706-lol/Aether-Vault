"""The compiled Dokany callbacks answer what the Python callbacks answer, and what they cannot answer they pass on. Called the
way Dokan calls them, without the driver."""
from __future__ import annotations

import ctypes
import sys

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.core import nativecore
from av_driver.errors import DriverError
from av_driver.fs import fastpath, mountindex, nativehost
from av_driver.fs.adapters import windows as w
from av_driver.fs.host import MountHost
from av_driver.fs.nativehost import NativeHost
from av_driver.fs.tree import ROOT, Tree
from av_driver.io.engine import Engine
from av_sdk.storage import Snapshot
from tests.driver.filesystem.test_host import entry
from tests.driver.io.faultsource import FaultySource

pytest.importorskip("av_driver._core", reason="the compiled core was not built here")
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Dokany exists on Windows only")

READ, WRITE = 0x80000000, 0x40000000
TIME = 1_700_000_000.0
LONG = "n" * 250
PATHS = ["\\", "\\README.md", "\\readme.MD", "\\models", "\\MODELS\\a.bin", "\\models\\a.bin", "\\models\\deep", "\\models\\deep\\b.txt",
         "\\empty", "\\ünï\\☃\U0001f600.txt", "\\" + LONG, "\\nope", "\\models\\nope", "\\README.md\\x", "\\README.md:av.provenance",
         "\\README.md:other", "\\.av-provenance", "\\.av-provenance\\README.md.json", "\\models/a.bin", "\\\\models\\\\a.bin\\"]


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)  # these tests are about the compiled core


class Side:
    """One host with its callbacks, as `DokanAdapter.serve` sets them up."""

    def __init__(self, service, files, compiled: bool, fast: bool = False) -> None:
        snap = Snapshot("c" * 64, "main", TIME, files)
        core = nativecore.built()
        self.number = 0
        if compiled:
            data = mountindex.build(snap, Tree.from_snapshot(snap))
            opened = mountindex.MountIndex(data, snap.commit)
            self.host = NativeHost(core, data, opened.snapshot("main"), service, tree=opened.tree())
        else:
            self.host = MountHost(snap, service)
        self.host.provenance_folder = True
        self.ops, self.keep = w.operations_for(self.host, lambda: None)
        self.options = w.Options()
        if compiled:
            if fast:
                self.host.fast = fastpath.FastPath(self.host, core, ctypes.cast(self.ops.ReadFile, ctypes.c_void_p).value)
                self.options.GlobalContext = self.host.fast.mount
                self.ops.ReadFile = dict(self.ops._fields_)["ReadFile"](core.dokan_read_address())
            else:
                self.number = self.options.GlobalContext = core.mount(0)
            w.attach(self.ops, self.host, core, self.options.GlobalContext)
        self.core, self.compiled = core, compiled

    def info(self, pid: int = 0):
        info = w.FileInfo()
        info.DokanOptions = ctypes.addressof(self.options)
        info.ProcessId = pid
        return ctypes.pointer(info)

    def open(self, path, disposition=w.FILE_OPEN, access=READ, options=0, pid=0):
        info = self.info(pid)
        return self.ops.ZwCreateFile(path, None, access, 0, 0, disposition, options, info), info

    def done(self, path, info):
        self.ops.Cleanup(path, info)
        self.ops.CloseFile(path, info)

    def read(self, path, info, size=4096, offset=0):
        buffer, done = ctypes.create_string_buffer(size), ctypes.c_uint32()
        status = self.ops.ReadFile(path, buffer, size, ctypes.byref(done), offset, info)
        return status, buffer.raw[:done.value]

    def information(self, path):
        out = w.ByHandle()
        status = self.ops.GetFileInformation(path, ctypes.byref(out), self.info())
        return status, bytes(out)

    def find(self, path):
        found = []
        fill = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.wintypes.WIN32_FIND_DATAW), ctypes.POINTER(w.FileInfo))(
            lambda data, _info: found.append(bytes(data.contents)) or 0)
        status = self.ops.FindFiles(path, ctypes.cast(fill, ctypes.c_void_p), self.info())
        return status, found

    def close(self):
        if self.compiled:
            self.core.dokan_detach(self.options.GlobalContext)
            if self.number:
                self.core.unmount(self.number)
        if self.host.fast is not None:
            self.host.fast.close()


@pytest.fixture
def sides(tmp_path):
    source = FaultySource()
    files = {
        "README.md": entry("README.md", source, b"hello world\n"),
        "models/a.bin": entry("models/a.bin", source, b"A" * 1500, b"B" * 1000, b"C" * 7),
        "models/deep/b.txt": entry("models/deep/b.txt", source, b"bee"),
        "empty": entry("empty", source),
        "ünï/☃\U0001f600.txt": entry("ünï/☃\U0001f600.txt", source, b"snow"),
        LONG: entry(LONG, source, b"long"),
    }
    cache = Cache(tmp_path / "cache", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 20))
    made = []

    def make(compiled, **kwargs):
        made.append(Side(service, files, compiled, **kwargs))
        return made[-1]

    yield make
    for side in made:
        side.close()
    engine.close()
    cache.close()


def test_names_attributes_and_listings_are_the_same(sides):
    python, compiled = sides(False), sides(True)
    for path in PATHS:
        assert compiled.information(path) == python.information(path), path
        assert compiled.find(path) == python.find(path), path


@pytest.mark.parametrize("disposition", [w.FILE_SUPERSEDE, w.FILE_OPEN, w.FILE_CREATE, w.FILE_OPEN_IF, w.FILE_OVERWRITE,
                                         w.FILE_OVERWRITE_IF])
def test_opening_answers_the_same_in_every_way_of_asking(sides, disposition):
    python, compiled = sides(False), sides(True)
    for path in PATHS:
        for access in (READ, WRITE):
            for options in (0, w.FILE_DIRECTORY_FILE, w.FILE_NON_DIRECTORY_FILE):
                got = []
                for side in (python, compiled):
                    status, info = side.open(path, disposition, access, options)
                    got.append((status, info.contents.IsDirectory, bool(info.contents.Context), side.host.open_count()))
                    side.done(path, info)
                    assert side.host.open_count() == 0 and info.contents.Context == 0
                assert got[0] == got[1], (path, access, options)


def test_the_plain_cases_need_no_python(sides, monkeypatch):
    compiled = sides(True)

    def refuse(*_args, **_kwargs):
        raise AssertionError("Python was asked")

    for name in ("lookup", "getattr", "readdir", "open", "release", "quiesce"):
        monkeypatch.setattr(compiled.host, name, refuse)
    ok = w.STATUS["STATUS_SUCCESS"]
    assert compiled.information("\\models\\a.bin")[0] == ok
    assert len(compiled.find("\\models")[1]) == 2 and compiled.find("\\")[0] == ok
    status, info = compiled.open("\\models\\a.bin", pid=4321)
    assert status == ok and compiled.host.open_count() == 1 and compiled.host.open_programs() == [4321]
    compiled.ops.Cleanup("\\models\\a.bin", info)
    assert compiled.host.open_count() == 0 and compiled.host.open_programs() == []
    compiled.ops.CloseFile("\\models\\a.bin", info)
    assert info.contents.Context == 0 and compiled.host.table.ino(1) is None
    status, folder = compiled.open("\\models")
    assert status == ok and folder.contents.IsDirectory == 1
    compiled.done("\\models", folder)


def test_reading_through_a_compiled_open(sides):
    python, compiled = sides(False), sides(True, fast=True)
    for side in (python, compiled):
        status, info = side.open("\\models\\a.bin", pid=4)
        assert status == 0
        assert side.read("\\models\\a.bin", info, 16, 1495) == (0, b"A" * 5 + b"B" * 11)
        assert side.read("\\models\\a.bin", info, 16, 1495) == (0, b"A" * 5 + b"B" * 11)  # armed: served without Python
        side.done("\\models\\a.bin", info)
        assert side.host.open_count() == 0
        assert side.host.served == 32  # what the compiled path served is accounted at close
        assert side.read("\\README.md", side.info()) == (0, b"hello world\n")  # a paging read without an open file
        assert side.host.open_count() == 0


def test_a_mount_that_is_going_away_takes_no_new_file(sides):
    for compiled in (False, True):
        side = sides(compiled)
        status, held = side.open("\\README.md")
        assert status == 0
        side.host.unmount()
        status, info = side.open("\\README.md")
        assert status == w.STATUS["STATUS_ACCESS_DENIED"] and not info.contents.Context
        assert side.information("\\README.md")[0] == 0
        side.done("\\README.md", held)
        with pytest.raises(DriverError, match="going away|unmounted"):
            side.host.open(side.host.lookup(ROOT, "README.md"))


def test_archives_folders_are_listed_by_python(sides):
    compiled = sides(True)
    compiled.core.dokan_detach(compiled.options.GlobalContext)
    compiled.host.archives = object()  # a mount with `--archives` adds names the index does not have
    compiled.ops, compiled.keep = w.operations_for(compiled.host, lambda: None)
    asked = []
    compiled.host.readdir = lambda ino, *a: asked.append(ino) or []
    w.attach(compiled.ops, compiled.host, compiled.core, compiled.options.GlobalContext)
    assert compiled.find("\\models") == (0, []) and asked


def test_the_host_refuses_what_the_base_host_refuses(sides):
    compiled = sides(True).host
    for bad, why in ((999, "no such entry"), (ROOT, "not a file")):
        with pytest.raises(DriverError, match=why):
            compiled.open(bad)
    with pytest.raises(DriverError, match="read-only"):
        compiled.open(compiled.lookup(ROOT, "empty"), 1)
    handle = compiled.open(compiled.lookup(ROOT, "empty"))
    compiled.opened_by(handle, 0)
    compiled.note_reader(handle)
    assert compiled.contexts.get(handle) == handle and compiled.contexts.get(77) is None and compiled.contexts.pop(0) is None
    assert compiled.read(handle, 0, 10) == b"" and compiled.open_count() == 1
    compiled.release(handle)
    with pytest.raises(DriverError, match="closed"):
        compiled.read(handle, 0, 1)


def test_a_callback_for_a_mount_that_is_gone(sides):
    compiled = sides(True)
    compiled.core.dokan_detach(compiled.options.GlobalContext)
    gone = 0xC000000D - (1 << 32)
    assert compiled.information("\\README.md")[0] == gone and compiled.find("\\")[0] == gone
    status, info = compiled.open("\\README.md")
    assert status == gone
    compiled.done("\\README.md", info)


# -- writable folders ---------------------------------------------------------------------------------------------


class Folder:
    """One `NativeOverlay` with two sets of callbacks over it: Python's alone, and the compiled ones in front of them."""

    def __init__(self, service, files, root) -> None:
        snap = Snapshot("c" * 64, "main", TIME, files)
        core = nativecore.built()
        tree = nativehost.index_tree(snap)
        self.host = nativehost.NativeOverlay(core, tree, snap, service, root)
        self.python, self.keep = w.operations_for(self.host, lambda: None)
        self.compiled, self.kept = w.operations_for(self.host, lambda: None)
        self.options = w.Options()
        self.number = self.options.GlobalContext = core.mount(0)
        w.attach(self.compiled, self.host, core, self.number)
        self.core = core

    def close(self):
        self.core.dokan_detach(self.number)
        self.core.unmount(self.number)

    def answers(self, operations, path):
        info = w.FileInfo()
        info.DokanOptions = ctypes.addressof(self.options)
        out, found = w.ByHandle(), []
        status = operations.GetFileInformation(path, ctypes.byref(out), ctypes.pointer(info))
        fill = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.wintypes.WIN32_FIND_DATAW), ctypes.POINTER(w.FileInfo))(
            lambda data, _info: found.append(bytes(data.contents)) or 0)
        listed = operations.FindFiles(path, ctypes.cast(fill, ctypes.c_void_p), ctypes.pointer(info))
        return status, bytes(out), listed, found

    def check(self, paths, why):
        for path in paths:
            assert self.answers(self.compiled, path) == self.answers(self.python, path), (why, path)


FOLDER_PATHS = ["\\", "\\README.md", "\\models", "\\models\\a.bin", "\\models\\deep", "\\models\\deep\\b.txt", "\\empty",
                "\\new", "\\new\\file", "\\moved", "\\moved\\a.bin", "\\moved\\deep\\b.txt", "\\README2", "\\models\\new.txt"]


def ino_of(host, path):
    ino = ROOT
    for part in [p for p in path.split("\\") if p]:
        ino = host.lookup(ino, part)
    return ino


@pytest.fixture
def folder(sides, tmp_path):
    base = sides(False).host
    made = Folder(base.service, dict(base.snapshot.files), tmp_path / "overlay")
    yield made
    made.close()


def test_a_writable_folder_answers_the_same_after_every_change(folder):
    host = folder.host
    folder.check(FOLDER_PATHS, "untouched")

    def write(path, data):
        handle = host.open(ino_of(host, path), 0o2)
        host.write(handle, 0, data)
        host.release(handle)

    def create(parent, name):
        host.release(host.create(ino_of(host, parent), name))

    steps = {
        "a file is written": lambda: write("\\models\\a.bin", b"changed"),
        "a file is made": lambda: create("\\models", "new.txt"),
        "a folder is made": lambda: (host.mkdir(ROOT, "new"), create("\\new", "file")),
        "a file is deleted": lambda: host.unlink(ROOT, "empty"),
        "a file is renamed": lambda: host.rename(ROOT, "README.md", ROOT, "README2"),
        "a point is saved": lambda: host.save_point("one"),
        "a folder is renamed": lambda: host.rename(ROOT, "models", ROOT, "moved"),
        "the folder goes back": lambda: host.restore_point(host.points()[0]["id"], host.snapshot),
        "everything is discarded": host.discard,
    }
    for why, step in steps.items():
        step()
        folder.check(FOLDER_PATHS, why)


def test_unchanged_entries_of_a_writable_folder_need_no_python_and_keep_their_numbers(folder, monkeypatch):
    host = folder.host
    before = {path: ino_of(host, path) for path in ("\\models\\a.bin", "\\models\\deep\\b.txt", "\\README.md")}
    host.mkdir(ROOT, "new")  # changes the root's names only
    for name in ("lookup", "getattr", "readdir"):
        monkeypatch.setattr(host, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("Python was asked")))
    status, out, listed, found = folder.answers(folder.compiled, "\\models\\a.bin")
    assert status == 0 and folder.answers(folder.compiled, "\\models\\deep")[3]
    info = w.ByHandle.from_buffer_copy(out)
    assert info.dwFileAttributes == w.ATTR_NORMAL and info.nFileIndexLow == before["\\models\\a.bin"]


def test_a_new_name_never_takes_a_number_of_the_version(folder):
    host = folder.host
    made = host.mkdir(ROOT, "new")
    others = {ino_of(host, path) for path in ("\\README.md", "\\models", "\\models\\a.bin")}
    assert made not in others and made > len(host.base_tree)
    host.rename(ROOT, "README.md", ROOT, "README2")
    create = host.create(ROOT, "README.md")  # the old name again: the moved file keeps the number
    host.release(create)
    assert ino_of(host, "\\README.md") != ino_of(host, "\\README2")

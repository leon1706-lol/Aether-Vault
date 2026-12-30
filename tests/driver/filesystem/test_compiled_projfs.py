"""The compiled ProjFS callbacks answer what the Python callbacks answer, and what they cannot answer they pass on. Called the
way Windows calls them, with stand-ins for the ProjFS functions, so no Windows feature is needed."""
from __future__ import annotations

import ctypes
import fnmatch
import sys

import pytest

from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.core import nativecore
from av_driver.fs import nativehost
from av_driver.fs.adapters import projfs
from av_driver.io.engine import Engine
from av_sdk.storage import Snapshot
from tests.driver.filesystem.test_host import entry
from tests.driver.io.faultsource import FaultySource

pytest.importorskip("av_driver._core", reason="the compiled core was not built here")
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ProjFS exists on Windows only")

TIME = 1_700_000_000.0
PATHS = ["", "README.md", "readme.MD", "models", "MODELS\\a.bin", "models\\a.bin", "models\\deep", "models\\deep\\b.txt",
         "empty", "ünï\\☃\U0001f600.txt", "nope", "models\\nope", "README.md\\x", "README.md:other"]
if sys.platform == "win32":
    W, U32, V = ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p
    cb = ctypes.WINFUNCTYPE
    P, G = ctypes.POINTER(projfs.CallbackData), ctypes.POINTER(projfs.Guid)


@pytest.fixture(autouse=True)
def compiled_core_chosen(monkeypatch):
    monkeypatch.delenv("AV_DRIVER_CORE", raising=False)  # these tests are about the compiled core


class Windows:
    """The ProjFS functions the callbacks use: what they hand to Windows is recorded."""

    def __init__(self) -> None:
        self.listed: list[tuple[str, bytes]] = []
        self.written: list[tuple[str, bytes]] = []
        self.room, self.write_result = 1 << 30, 0

        def match(name, pattern):
            return fnmatch.fnmatchcase(name.casefold(), pattern.casefold())

        def compare(a, b):
            return (a.casefold() > b.casefold()) - (a.casefold() < b.casefold())

        def fill(name, info, _buffer):
            if len(self.listed) >= self.room:
                return projfs.INSUFFICIENT_BUFFER
            self.listed.append((name, ctypes.string_at(info, ctypes.sizeof(projfs.BasicInfo))))
            return 0

        def write(_context, name, info, size):
            assert size == ctypes.sizeof(projfs.PlaceholderInfo)
            self.written.append((name, ctypes.string_at(info, size)))
            return self.write_result

        self.PrjFileNameMatch = cb(ctypes.c_ubyte, W, W)(match)
        self.PrjFileNameCompare = cb(ctypes.c_int, W, W)(compare)
        self.PrjFillDirEntryBuffer = cb(projfs.HRESULT, W, ctypes.POINTER(projfs.BasicInfo), V)(fill)
        self.PrjWritePlaceholderInfo = cb(projfs.HRESULT, V, W, ctypes.POINTER(projfs.PlaceholderInfo), U32)(write)
        self.PrjAllocateAlignedBuffer = cb(V, V, ctypes.c_size_t)(lambda *_: None)
        self.PrjFreeAlignedBuffer = cb(None, V)(lambda *_: None)
        self.PrjWriteFileData = cb(projfs.HRESULT, V, G, V, ctypes.c_uint64, U32)(lambda *_: 0)


class Side:
    def __init__(self, service, files, compiled: bool) -> None:
        snap = Snapshot("c" * 64, "main", TIME, files)
        core = nativecore.built()
        self.host = nativehost.plain_host(snap, service, None, nativehost.index_tree(snap), True) if compiled else \
            nativehost.MountHost(snap, service)
        self.windows = Windows()
        self.provider = projfs.Provider(self.host, compiled=compiled)
        self.session = projfs._Session(self.windows, self.provider)
        self.core, self.number = core, self.session.compile(self.host, core) if compiled else 0
        self.wrap()

    def wrap(self) -> None:
        """The callbacks as they stand in the table now."""
        table = self.session.table
        self.start_, self.end_ = (cb(projfs.HRESULT, P, G)(table.Start), cb(projfs.HRESULT, P, G)(table.End))
        self.get_ = cb(projfs.HRESULT, P, G, W, V)(table.Get)
        self.placeholder_ = cb(projfs.HRESULT, P)(table.Placeholder)

    def data(self, path: str, flags: int = 0):
        data = projfs.CallbackData()
        data.FilePathName, data.Flags, data.InstanceContext = path, flags, self.number or None
        return ctypes.pointer(data)

    def listing(self, path, pattern=None, flags=0, key=1, room=1 << 30):
        guid = projfs.Guid()
        guid.bytes[0] = key
        self.windows.listed, self.windows.room = [], room
        assert self.start_(self.data(path), ctypes.byref(guid)) == 0
        results = []
        while True:
            before = len(self.windows.listed)
            results.append(self.get_(self.data(path, flags), ctypes.byref(guid), pattern, None))
            flags &= ~projfs.RESTART_SCAN
            if len(self.windows.listed) == before or results[-1] != 0:
                break
            self.windows.room = len(self.windows.listed) + room
        assert self.end_(self.data(path), ctypes.byref(guid)) == 0
        return results[-1], self.windows.listed

    def placeholder(self, path):
        self.windows.written = []
        return self.placeholder_(self.data(path)), self.windows.written

    def close(self):
        if self.number:
            self.core.projfs_detach(self.number)


@pytest.fixture
def sides(tmp_path):
    source = FaultySource()
    files = {
        "README.md": entry("README.md", source, b"hello world\n"),
        "models/a.bin": entry("models/a.bin", source, b"A" * 1500),
        "models/deep/b.txt": entry("models/deep/b.txt", source, b"bee"),
        "empty": entry("empty", source),
        "ünï/☃\U0001f600.txt": entry("ünï/☃\U0001f600.txt", source, b"snow"),
    }
    cache = Cache(tmp_path / "cache", budget_bytes=1_000_000)
    engine = Engine(source, cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "local:test", MemoryCache(1 << 20))
    made = [Side(service, files, False), Side(service, files, True)]
    yield made
    made[1].close()
    engine.close()
    cache.close()


def test_listings_and_placeholders_are_the_same(sides):
    python, compiled = sides
    for path in PATHS:
        assert compiled.placeholder(path) == python.placeholder(path), path
        if path in ("", "models", "MODELS", "models\\deep", "nope", "README.md"):
            for flags, room, pattern in ((0, 1 << 30, None), (projfs.SINGLE_ENTRY, 1 << 30, "*"), (0, 1, "*"),
                                         (projfs.RESTART_SCAN, 2, "*E*")):
                assert compiled.listing(path, pattern, flags, room=room) == python.listing(path, pattern, flags, room=room), (path, flags)
    assert [name for name, _ in compiled.listing("")[1]] == ["empty", "models", "README.md", "ünï"]


def test_the_index_answers_without_python(sides, monkeypatch):
    _, compiled = sides
    asked = []
    for name in ("getattr", "readdir", "lookup"):
        real = getattr(compiled.host, name)
        monkeypatch.setattr(compiled.host, name, lambda *a, _name=name, _real=real: asked.append(_name) or _real(*a))
    assert compiled.placeholder("models\\deep\\b.txt")[0] == 0 and compiled.listing("models")[0] == 0
    assert asked == []
    compiled.placeholder("MODELS")  # another spelling is Python's to find
    assert asked


def test_an_unmount_removes_what_the_compiled_callbacks_put_there(sides):
    _, compiled = sides
    core, number = compiled.core, compiled.number
    assert core.projfs_idle(number) > 1e9  # never asked
    compiled.placeholder("models\\deep\\b.txt")
    assert compiled.provider.paths() == ["models", "models\\deep", "models\\deep\\b.txt"]
    compiled.windows.write_result = projfs.ACCESS_DENIED  # Windows took nothing
    compiled.placeholder("empty")
    assert "empty" not in compiled.provider.paths()
    assert core.projfs_idle(number) < 5
    assert compiled.provider.drain(quiet=0.1, limit=5)
    assert compiled.placeholder("models\\a.bin") == (projfs.ACCESS_DENIED, [])
    assert compiled.listing("models")[0] == 0  # listing stays answered while draining, as in Python


def test_a_folder_that_python_lists_stays_pythons_to_its_end(sides, monkeypatch):
    python, compiled = sides
    compiled.close()
    with monkeypatch.context() as patch:  # a mount with names the index does not have, as with archives
        patch.setattr(compiled.host, "archives", object(), raising=False)
        compiled.number = compiled.session.compile(compiled.host, compiled.core)
    compiled.wrap()
    assert compiled.listing("models", room=1) == python.listing("models", room=1)
    assert [name for name, _ in compiled.windows.listed] == ["a.bin", "deep"]
    assert compiled.session._scans == {}  # Python's own note of the enumeration is gone again


def test_a_mount_that_is_gone_answers_nothing(sides):
    _, compiled = sides
    core, number = compiled.core, compiled.number
    core.projfs_detach(number)
    guid = projfs.Guid()
    assert compiled.placeholder("models") == (projfs.ACCESS_DENIED, [])
    assert compiled.start_(compiled.data("models"), ctypes.byref(guid)) == projfs.ACCESS_DENIED
    assert compiled.end_(compiled.data("models"), ctypes.byref(guid)) == projfs.ACCESS_DENIED
    assert compiled.get_(compiled.data("models"), ctypes.byref(guid), None, None) == projfs.ACCESS_DENIED
    core.projfs_drain(number)
    assert core.projfs_placed(number) == [] and core.projfs_idle(number) > 1e9

"""The Dokany callbacks, called the way Dokan calls them but without the driver: statuses, handles and the file operations of
an editable folder."""
from __future__ import annotations

import ctypes
import sys

import pytest

from av_driver.fs.adapters import windows as w
from tests.driver.filesystem.test_host import mount  # noqa: F401  (fixture)
from tests.driver.filesystem.test_overlay import env  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ctypes.WINFUNCTYPE exists only on Windows")

GENERIC_WRITE, GENERIC_READ = 0x40000000, 0x80000000
OK = w.STATUS["STATUS_SUCCESS"]


class Dokan:
    """One operation table and the file context Dokan would keep per open file."""

    def __init__(self, host) -> None:
        self.ready = []
        self.ops, self.keep = w.operations_for(host, lambda: self.ready.append(True))

    def file(self):
        return ctypes.pointer(w.FileInfo())

    def open(self, name, disposition=w.FILE_OPEN, access=GENERIC_READ, options=0, info=None):
        info = info or self.file()
        return self.ops.ZwCreateFile(name, None, access, 0, 0, disposition, options, info), info

    def read(self, name, info, size=64, offset=0):
        buffer, done = ctypes.create_string_buffer(size), ctypes.c_uint32()
        status = self.ops.ReadFile(name, buffer, size, ctypes.byref(done), offset, info)
        return status, buffer.raw[:done.value]

    def write(self, name, info, data, offset=0):
        done = ctypes.c_uint32()
        status = self.ops.WriteFile(name, data, len(data), ctypes.byref(done), offset, info)
        return status, done.value

    def close(self, name, info):
        self.ops.Cleanup(name, info)
        self.ops.CloseFile(name, info)

    def names(self, name):
        found = []
        fill = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.wintypes.WIN32_FIND_DATAW), ctypes.POINTER(w.FileInfo))(
            lambda data, _info: found.append(data.contents.cFileName) or 0)
        assert self.ops.FindFiles(name, ctypes.cast(fill, ctypes.c_void_p), self.file()) == OK
        return found


def test_an_editable_folder_creates_writes_moves_and_deletes(env):  # noqa: F811
    make, _, _ = env
    host = make()
    dokan = Dokan(host)

    status, made = dokan.open("\\new.txt", w.FILE_CREATE, GENERIC_WRITE)
    assert status == OK and dokan.write("\\new.txt", made, b"hello") == (OK, 5)
    made.contents.WriteToEndOfFile = 1
    assert dokan.write("\\new.txt", made, b"!") == (OK, 1)
    assert dokan.ops.FlushFileBuffers("\\new.txt", made) == OK
    assert dokan.read("\\new.txt", made) == (OK, b"hello!")
    dokan.close("\\new.txt", made)
    assert dokan.write("\\new.txt", dokan.file(), b"x")[0] == w.STATUS["STATUS_ACCESS_DENIED"]
    assert dokan.read("\\new.txt", dokan.file()) == (OK, b"hello!")  # paging reads come without an open file

    assert dokan.open("\\dir", w.FILE_CREATE, options=w.FILE_DIRECTORY_FILE)[0] == OK
    assert dokan.open("\\dir", w.FILE_CREATE)[0] == w.STATUS["STATUS_OBJECT_NAME_COLLISION"]
    assert dokan.open("\\dir", w.FILE_OPEN_IF)[0] == OK
    assert dokan.open("\\dir", options=w.FILE_NON_DIRECTORY_FILE)[0] == w.STATUS["STATUS_FILE_IS_A_DIRECTORY"]
    assert dokan.open("\\new.txt", options=w.FILE_DIRECTORY_FILE)[0] == w.STATUS["STATUS_NOT_A_DIRECTORY"]
    assert dokan.open("\\new.txt", w.FILE_CREATE)[0] == w.STATUS["STATUS_OBJECT_NAME_COLLISION"]
    assert dokan.open("\\nope")[0] == w.STATUS["STATUS_OBJECT_NAME_NOT_FOUND"]
    status, again = dokan.open("\\new.txt", w.FILE_OVERWRITE_IF, GENERIC_WRITE)
    assert status == w.STATUS["STATUS_OBJECT_NAME_COLLISION"] and dokan.read("\\new.txt", again) == (OK, b"")
    assert dokan.ops.SetEndOfFile("\\new.txt", 3, again) == OK and dokan.ops.SetAllocationSize("\\new.txt", 9, again) == OK
    assert dokan.read("\\new.txt", again)[1] == b"\0\0\0"
    dokan.close("\\new.txt", again)

    assert dokan.ops.MoveFile("\\new.txt", "\\dir\\moved.txt", 0, dokan.file()) == OK
    assert dokan.ops.MoveFile("\\dir\\moved.txt", "\\README.md", 0, dokan.file()) == w.STATUS["STATUS_OBJECT_NAME_COLLISION"]
    assert dokan.ops.MoveFile("\\dir\\moved.txt", "\\README.md", 1, dokan.file()) == OK
    assert dokan.ops.DeleteDirectory("\\models", dokan.file()) == w.STATUS["STATUS_DIRECTORY_NOT_EMPTY"]
    assert dokan.ops.DeleteDirectory("\\dir", dokan.file()) == OK and dokan.ops.DeleteFile("\\README.md", dokan.file()) == OK
    for name, directory in (("\\README.md", 0), ("\\dir", 1), ("\\gone", 0)):
        info = dokan.file()
        info.contents.DeletePending, info.contents.IsDirectory = 1, directory
        dokan.ops.Cleanup(name, info)
    assert dokan.names("\\") == ["models"]

    free = [ctypes.c_uint64() for _ in range(3)]
    assert dokan.ops.GetDiskFreeSpace(*map(ctypes.byref, free), dokan.file()) == OK and free[0].value > 0
    assert dokan.ops.SetFileAttributes("\\models", 0, dokan.file()) == OK
    assert dokan.ops.Mounted("R:", dokan.file()) == OK and dokan.ready == [True]


def test_a_read_only_folder_refuses_every_change(mount):  # noqa: F811
    host, _ = mount
    dokan = Dokan(host)
    protected = w.STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
    assert dokan.open("\\README.md", access=GENERIC_WRITE)[0] == protected
    for call in (dokan.ops.DeleteFile, dokan.ops.DeleteDirectory):
        assert call("\\README.md", dokan.file()) == protected
    assert dokan.ops.MoveFile("\\README.md", "\\x", 0, dokan.file()) == protected
    status, info = dokan.open("\\README.md")
    assert status == OK and dokan.ops.FlushFileBuffers("\\README.md", info) == OK
    described = w.ByHandle()
    assert dokan.ops.GetFileInformation("\\README.md", ctypes.byref(described), info) == OK
    assert described.nFileSizeLow == len(b"hello world\n") and described.dwFileAttributes == w.ATTR_READONLY
    dokan.close("\\README.md", info)
    assert sorted(dokan.names("\\")) == ["README.md", "empty", "models"]
    free = [ctypes.c_uint64() for _ in range(3)]
    assert dokan.ops.GetDiskFreeSpace(*map(ctypes.byref, free), dokan.file()) == OK
    assert free[0].value == 0 and free[1].value == host.total_size()
    name, system, serial, longest, flags = (ctypes.create_unicode_buffer(32), ctypes.create_unicode_buffer(32),
                                            ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32())
    assert dokan.ops.GetVolumeInformation(name, 32, ctypes.byref(serial), ctypes.byref(longest), ctypes.byref(flags),
                                          system, 32, dokan.file()) == OK
    assert (name.value, system.value, longest.value) == ("Aether-Vault", "AVFS", 255) and flags.value & 0x80000

"""The optional Windows filter `avfltr.sys` (source in `native/windows-driver`, not released: it has no signature): in a
read-only `--guarantee complete` mount, opening a file for reading goes to its verified local copy. When the filter is
not loaded, which is the normal case, nothing here does anything."""
from __future__ import annotations

import ctypes
import logging
import struct
import sys
from typing import Any

from av_driver.errors import DriverError

log = logging.getLogger("av_driver")

PORT = "\\AvfltrPort"
VERSION = 2
ADD, CLEAR = 2, 3
PATH_CHARS = 32767
_HEADER = struct.Struct("<IIHH")  # AVFLTR_MESSAGE up to Paths
VOLUME_NAME_NT = 0x2
IDENTITY_BYTES = 24  # FILE_ID_INFO: volume serial and 128-bit file id
_FILE_ID_INFO = 18


def message(command: int, source: str = "", target: str = "", identity: bytes = bytes(IDENTITY_BYTES)) -> bytes:
    a, b = source.encode("utf-16-le"), target.encode("utf-16-le")
    if len(a) // 2 > PATH_CHARS or len(b) // 2 > PATH_CHARS:
        raise DriverError("mount_failed", "a path is too long for the kernel filter")
    return _HEADER.pack(VERSION, command, len(a) // 2, len(b) // 2) + identity + a + b


class Filter:
    """One connection. Closing it takes back everything it added."""

    def __init__(self, library: Any, handle: Any) -> None:
        self.library, self.handle = library, handle

    @classmethod
    def connect(cls, library: Any = None) -> Filter | None:
        """None when the filter is not loaded."""
        if library is None:
            if sys.platform != "win32":
                return None
            try:
                library = ctypes.WinDLL("fltlib")  # type: ignore[attr-defined,unused-ignore]
            except OSError:  # pragma: no cover - fltlib is part of Windows
                return None
        handle = ctypes.c_void_p()
        result = library.FilterConnectCommunicationPort(PORT, 0, None, 0, None, ctypes.byref(handle))
        return cls(library, handle) if result == 0 else None

    def send(self, data: bytes) -> None:
        out, returned = ctypes.create_string_buffer(4), ctypes.c_ulong()
        result = self.library.FilterSendMessage(self.handle, ctypes.create_string_buffer(data, len(data)), len(data), out,
                                                4, ctypes.byref(returned))
        if result != 0:
            raise DriverError("mount_failed", f"the kernel filter refused a message (0x{result & 0xFFFFFFFF:08x})")

    def add(self, source: str, target: str, identity: bytes = bytes(IDENTITY_BYTES)) -> None:
        self.send(message(ADD, source, target, identity))

    def close(self) -> None:
        if self.handle is not None:
            ctypes.windll.kernel32.CloseHandle(self.handle) if sys.platform == "win32" else None  # type: ignore[attr-defined,unused-ignore]
            self.handle = None


def nt_path(path: str, kernel32: Any = None) -> str:
    """The \\Device\\... name of an existing file or folder, as the filter sees it."""
    kernel32 = kernel32 or ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(path, 0x80, 7, None, 3, 0x02000000, None)  # attributes only; folders too
    if handle in (None, ctypes.c_void_p(-1).value):
        raise DriverError("mount_failed", f"cannot open {path}")
    try:
        buffer = ctypes.create_unicode_buffer(PATH_CHARS)
        length = kernel32.GetFinalPathNameByHandleW(ctypes.c_void_p(handle), buffer, PATH_CHARS, VOLUME_NAME_NT)
        if not 0 < length < PATH_CHARS:
            raise DriverError("mount_failed", f"cannot name {path}")
        return buffer.value
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def file_identity(path: str, kernel32: Any = None) -> bytes:
    """Which file this is, so the filter opens it and nothing a link put in its place. A link is not followed here."""
    kernel32 = kernel32 or ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(path, 0x80, 7, None, 3, 0x02200000, None)  # OPEN_REPARSE_POINT
    if handle in (None, ctypes.c_void_p(-1).value):
        raise DriverError("mount_failed", f"cannot open {path}")
    try:
        buffer = ctypes.create_string_buffer(IDENTITY_BYTES)
        if not kernel32.GetFileInformationByHandleEx(ctypes.c_void_p(handle), _FILE_ID_INFO, buffer, IDENTITY_BYTES):
            raise DriverError("mount_failed", f"cannot identify {path}")
        return buffer.raw
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def offer(connection: Filter, point: str, copies: list[tuple[str, str, int]], name: Any = nt_path,
          identity: Any = file_identity) -> int:
    """Registers each (path in the mount, local copy, size). A refusal is logged; the mount keeps serving that file."""
    root = name(point).rstrip("\\")
    count = 0
    for path, copy, _size in copies:
        try:
            connection.add(f"{root}\\{path.replace('/', chr(92))}", name(copy), identity(copy))
            count += 1
        except DriverError as error:
            log.warning("kernel filter: %s: %s", path, error)
    return count

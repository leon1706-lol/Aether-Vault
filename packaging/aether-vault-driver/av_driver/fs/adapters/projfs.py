"""The second Windows adapter, on Windows Projected File System (part of Windows, no third-party driver). Read-only mounts only,
chosen with `--adapter projfs` and never switched to silently. Structure layouts follow `projectedfslib.h` of SDK 10.0.26100.

Limits that come with ProjFS itself, shown by `status` and in the docs: files a program opened stay on disk as real copies until
the unmount; a *new* file cannot be refused, so it is counted, left where it is, and never enters a commit; no drive letters."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
import uuid
from collections.abc import Callable
from functools import cmp_to_key
from typing import Any

from av_driver.core import nativecore
from av_driver.errors import DriverError
from av_driver.fs.adapters.windows import ATTR_DIRECTORY, ATTR_READONLY, to_filetime
from av_driver.fs.host import MountHost
from av_driver.fs.tree import DIR, ROOT

S_OK = 0


def _win32(code: int) -> int:
    """HRESULT_FROM_WIN32, as the signed value a callback returns."""
    return ctypes.c_int32(0x80070000 | code).value


NOT_FOUND = _win32(2)
ACCESS_DENIED = _win32(5)
INSUFFICIENT_BUFFER = _win32(122)
CORRUPT = _win32(1392)
UNREACHABLE = _win32(1231)
FAILED = _win32(31)
ERRORS = {"not_found": NOT_FOUND, "integrity_failed": CORRUPT, "unavailable_offline": UNREACHABLE, "read_only": ACCESS_DENIED,
          "switched_off": ACCESS_DENIED, "access_denied": ACCESS_DENIED, "auth_failed": ACCESS_DENIED}

NOTIFY_NEW_FILE, NOTIFY_PRE_DELETE, NOTIFY_PRE_RENAME, NOTIFY_PRE_HARDLINK, NOTIFY_PRE_CONVERT = 0x4, 0x10, 0x20, 0x40, 0x1000
NOTIFY_MASK = NOTIFY_NEW_FILE | NOTIFY_PRE_DELETE | NOTIFY_PRE_RENAME | NOTIFY_PRE_HARDLINK | NOTIFY_PRE_CONVERT
REFUSED = (NOTIFY_PRE_DELETE, NOTIFY_PRE_RENAME, NOTIFY_PRE_HARDLINK, NOTIFY_PRE_CONVERT)
RESTART_SCAN, SINGLE_ENTRY = 1, 2
CHUNK = 1 << 20
QUIET_SECONDS, DRAIN_SECONDS = 0.5, 10.0

HRESULT = ctypes.c_int32


class Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]


class VersionInfo(ctypes.Structure):
    _fields_ = [("ProviderID", ctypes.c_ubyte * 128), ("ContentID", ctypes.c_ubyte * 128)]


class BasicInfo(ctypes.Structure):
    _fields_ = [("IsDirectory", ctypes.c_ubyte), ("FileSize", ctypes.c_int64), ("CreationTime", ctypes.c_int64),
                ("LastAccessTime", ctypes.c_int64), ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                ("FileAttributes", ctypes.c_uint32)]


class PlaceholderInfo(ctypes.Structure):
    _fields_ = [("FileBasicInfo", BasicInfo), ("EaBufferSize", ctypes.c_uint32), ("OffsetToFirstEa", ctypes.c_uint32),
                ("SecurityBufferSize", ctypes.c_uint32), ("OffsetToSecurityDescriptor", ctypes.c_uint32),
                ("StreamsInfoBufferSize", ctypes.c_uint32), ("OffsetToFirstStreamInfo", ctypes.c_uint32),
                ("VersionInfo", VersionInfo), ("VariableData", ctypes.c_ubyte * 1)]


class CallbackData(ctypes.Structure):
    _fields_ = [("Size", ctypes.c_uint32), ("Flags", ctypes.c_uint32), ("Context", ctypes.c_void_p), ("CommandId", ctypes.c_int32),
                ("FileId", Guid), ("DataStreamId", Guid), ("FilePathName", ctypes.c_wchar_p), ("VersionInfo", ctypes.c_void_p),
                ("TriggeringProcessId", ctypes.c_uint32), ("TriggeringProcessImageFileName", ctypes.c_wchar_p),
                ("InstanceContext", ctypes.c_void_p)]


class NotificationMapping(ctypes.Structure):
    _fields_ = [("NotificationBitMask", ctypes.c_uint32), ("NotificationRoot", ctypes.c_wchar_p)]


class StartOptions(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("PoolThreadCount", ctypes.c_uint32), ("ConcurrentThreadCount", ctypes.c_uint32),
                ("NotificationMappings", ctypes.POINTER(NotificationMapping)), ("NotificationMappingsCount", ctypes.c_uint32)]


class Provider:
    """What the callbacks answer, independent of ctypes: names, sizes and bytes of one host."""

    compiled: tuple[Any, int] | None = None  # (core, number) while compiled callbacks stand in front

    def __init__(self, host: MountHost, compiled: bool = False) -> None:
        self.host = host
        self.added: set[str] = set()  # files programs created in the folder; they are not part of the version
        self.draining = False  # unmounting: every new request for data is refused
        self.last_call = time.monotonic()
        self._lock = threading.Lock()
        # versions that load when opened, and those the index describes, are not walked in advance
        self.lazy = compiled or bool(getattr(host, "lazy", False))
        self._folded: dict[str, tuple[str, int]] = ({"": ("", ROOT)} if self.lazy else
                                                    {path.casefold(): (path, ino) for path, ino in self._walk(ROOT, "")})

    def _walk(self, ino: int, prefix: str) -> Any:
        yield prefix, ino
        for name, child, _kind in self.host.readdir(ino) if self.host.getattr(ino).kind == DIR else ():
            yield from self._walk(child, f"{prefix}\\{name}" if prefix else name)

    def drain(self, quiet: float = QUIET_SECONDS, limit: float = DRAIN_SECONDS, sleep: Callable[[float], None] = time.sleep) -> bool:
        """Refuses new data and waits until Windows has stopped asking. Stopping ProjFS with a read still pending completes that
        read with zeros, so this comes first; False when programs were still asking at `limit`."""
        self.draining = True
        if self.compiled is not None:
            self.compiled[0].projfs_drain(self.compiled[1])
        end = time.monotonic() + limit
        self.last_call = max(self.last_call, time.monotonic())
        while time.monotonic() - self._last_call() < quiet:
            if time.monotonic() >= end:
                return False
            sleep(quiet / 10)
        return True

    def _last_call(self) -> float:
        if self.compiled is None:
            return self.last_call
        core, number = self.compiled
        return max(self.last_call, time.monotonic() - float(core.projfs_idle(number)))

    def find(self, path: str) -> tuple[str, int]:
        """(the version's own spelling, inode) of a Windows path, ignoring case."""
        found = self._folded.get((path or "").casefold())
        if found is None and self.lazy and path:
            found = self._search(path)
        if found is None:
            raise DriverError("not_found", "no such entry")
        return found

    def _search(self, path: str) -> tuple[str, int] | None:
        head, _, leaf = path.rpartition("\\")
        own, ino = self.find(head)
        if self.host.getattr(ino).kind != DIR:
            return None
        wanted = leaf.casefold()
        listed = {name.casefold(): (name, child) for name, child, _kind in self.host.readdir(ino)}
        if wanted in listed:
            name, child = listed[wanted]
        else:
            try:  # a folder that exists but is not listed (an older commit under commits/)
                child, name = self.host.lookup(ino, leaf), leaf
            except DriverError:
                return None
        spelled = f"{own}\\{name}" if own else name
        self._folded[spelled.casefold()] = (spelled, child)
        return spelled, child

    def paths(self) -> list[str]:
        """Every path of the version that may be in the folder by now: what an unmount removes."""
        found = [path for path, ino in self._folded.values() if ino != ROOT]
        if self.compiled is None:
            return found
        core, number = self.compiled
        placed = set(found)
        for path in core.projfs_placed(number):
            parts = path.split("\\")
            placed.update("\\".join(parts[:i]) for i in range(1, len(parts) + 1))
        return sorted(placed)

    def basic(self, ino: int) -> BasicInfo:
        attributes = self.host.getattr(ino)
        info = BasicInfo()
        info.IsDirectory = attributes.kind == DIR
        info.FileSize = 0 if attributes.kind == DIR else attributes.size
        info.CreationTime = info.LastAccessTime = info.LastWriteTime = info.ChangeTime = to_filetime(attributes.mtime)
        info.FileAttributes = ATTR_DIRECTORY if attributes.kind == DIR else ATTR_READONLY
        return info

    def entries(self, path: str, matches: Callable[[str], bool], compare: Callable[[str, str], int]) -> list[tuple[str, int]]:
        _own, ino = self.find(path)
        found = {name: child for name, child, _kind in self.host.readdir(ino) if matches(name)}
        return [(name, found[name]) for name in sorted(found, key=cmp_to_key(compare))]

    def refuse_while_draining(self) -> None:
        if self.draining:
            raise DriverError("switched_off", "this mount is being unmounted")

    def read(self, path: str, offset: int, length: int) -> bytes:
        self.refuse_while_draining()
        _own, ino = self.find(path)
        handle = self.host.open(ino)
        try:
            return self.host.read(handle, offset, length)
        finally:
            self.host.release(handle)

    def notify(self, path: str, kind: int) -> int:
        """Refuses every change to what the version holds; a program's own new files are its own business."""
        try:
            self.find(path)
        except DriverError:
            if kind == NOTIFY_NEW_FILE:
                with self._lock:
                    self.added.add(path)
            return S_OK
        return ACCESS_DENIED if kind in REFUSED else S_OK


def status_of(exc: BaseException) -> int:
    return ERRORS.get(getattr(exc, "reason", ""), FAILED)


def _system() -> Any:
    """Delete calls through ctypes, which releases Python's lock around them: the serving process may then remove its own
    placeholders while its callbacks are still able to run."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name in ("DeleteFileW", "RemoveDirectoryW"):
        getattr(kernel, name).argtypes = [ctypes.c_wchar_p]
    kernel.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    return kernel


def remove_ours(point: str, paths: list[str], system: Any = None) -> None:
    """Removes what the mount put into `point` (only paths of the version), deepest first. A file a program holds open, and a
    folder that still holds a program's own file, stay."""
    system = system or _system()
    for path in sorted(paths, key=lambda p: (-p.count("\\"), p)):
        target = os.path.join(point, path)
        system.SetFileAttributesW(target, 0x80)  # FILE_ATTRIBUTE_NORMAL: read-only files cannot be deleted
        if not system.DeleteFileW(target):
            system.RemoveDirectoryW(target)


# PRJ_FILE_STATE: a placeholder (possibly with changed metadata) whose bytes were never written to disk
_PLACEHOLDER, _HYDRATED, _DIRTY, _FULL, _TOMBSTONE = 1, 2, 4, 8, 16


def unfetched(state: int) -> bool:
    return bool(state & (_PLACEHOLDER | _DIRTY)) and not state & (_HYDRATED | _FULL | _TOMBSTONE)


def _on_disk_state(path: str) -> int:  # pragma: no cover - needs the Windows feature; run by the Windows mount tests
    """0 when nothing of it is on disk; asking never makes ProjFS call back."""
    state = ctypes.c_uint32(0)
    library = ctypes.WinDLL("ProjectedFSLib.dll")
    library.PrjGetOnDiskFileState.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
    library.PrjGetOnDiskFileState.restype = HRESULT
    return state.value if library.PrjGetOnDiskFileState(path, ctypes.byref(state)) == S_OK else 0


def clear(point: str, paths: Callable[[], list[str]], remove: Callable[[str, list[str]], None],
          state: Callable[[str], int] = _on_disk_state, sleep: Callable[[float], None] = time.sleep) -> int:
    """Removes the mount's files and waits for unfetched ones a program still holds open. ProjFS must not stop before: a
    program that reads such a file afterwards can get zeros, not an error. Returns how often it had to try again."""
    tries = 0
    while True:
        found = paths()
        remove(point, found)
        held = (os.path.join(point, path) for path in found)
        # a folder never counts: it stays "unfetched" for good and holds no bytes (state first, so nothing virtual is touched)
        if not any(unfetched(state(target)) and not os.path.isdir(target) for target in held):
            return tries
        tries += 1
        sleep(min(0.01 * tries, 0.5))


def renew(point: str) -> list[str]:
    """What is left in `point`. An empty folder is made anew, which also drops the ProjFS mark on it."""
    left = sorted(os.listdir(point))
    if not left:
        os.rmdir(point)
        os.mkdir(point)
    return left


class ProjfsAdapter:
    name = "projfs"
    naming = "windows"
    writable = False
    limits = ("read-only", "opened files stay on disk until the unmount", "new files programs create cannot be refused")

    def __init__(self) -> None:
        self._stops: dict[str, threading.Event] = {}
        self._gone: dict[str, threading.Event] = {}

    def available(self) -> bool:
        if sys.platform != "win32":
            return False
        return os.path.isfile(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "ProjectedFSLib.dll"))

    def serve(self, host: MountHost, point: str, ready: Callable[[], None]) -> None:  # pragma: no cover - needs the Windows feature; run by the Windows mount tests
        if getattr(host, "writable", False):
            raise DriverError("mount_failed", "ProjFS mounts are read-only: use the Dokany adapter for an overlay")
        lib = ctypes.WinDLL("ProjectedFSLib.dll")
        core = nativecore.core() if hasattr(host, "table") else None  # a host with an index
        provider = Provider(host, compiled=core is not None)
        session = _Session(lib, provider)
        context = ctypes.c_void_p()
        renew(point)  # a folder that kept a program's file at the last unmount still carries the old mark
        lib.PrjMarkDirectoryAsPlaceholder.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(Guid)]
        lib.PrjMarkDirectoryAsPlaceholder.restype = HRESULT
        guid = Guid.from_buffer_copy(uuid.uuid4().bytes_le)
        result = lib.PrjMarkDirectoryAsPlaceholder(point, None, None, ctypes.byref(guid))
        if result != S_OK:
            raise DriverError("mount_failed", f"ProjFS refused the folder (0x{result & 0xFFFFFFFF:08x})")
        mapping = NotificationMapping(NOTIFY_MASK, "")
        options = StartOptions(0, 0, 0, ctypes.pointer(mapping), 1)
        lib.PrjStartVirtualizing.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        lib.PrjStartVirtualizing.restype = HRESULT
        number = session.compile(host, core) if core is not None else 0
        result = lib.PrjStartVirtualizing(point, ctypes.byref(session.table), number or None, ctypes.byref(options), ctypes.byref(context))
        if result != S_OK:
            if core is not None:
                core.projfs_detach(number)
            renew(point)
            raise DriverError("mount_failed", f"ProjFS refused the mount (0x{result & 0xFFFFFFFF:08x}); is the Windows feature "
                                              "'Projected File System' on?")
        stop, gone = self._stops.setdefault(point, threading.Event()), self._gone.setdefault(point, threading.Event())
        try:
            ready()
            stop.wait()
        finally:
            provider.drain()
            clear(point, provider.paths, remove_ours)  # while still running, so no program is left holding an unfetched file
            lib.PrjStopVirtualizing.argtypes = [ctypes.c_void_p]
            lib.PrjStopVirtualizing.restype = None
            lib.PrjStopVirtualizing(context)
            remove_ours(point, provider.paths())
            if core is not None:
                core.projfs_detach(number)
            renew(point)
            gone.set()
            self._stops.pop(point, None)
            self._gone.pop(point, None)

    def unmount(self, point: str) -> None:  # pragma: no cover - needs a real mount
        stop, gone = self._stops.get(point), self._gone.get(point)
        if stop is not None and gone is not None:
            stop.set()
            gone.wait(30)


class _Session:  # pragma: no cover - ctypes glue around `Provider`, run by the Windows mount tests
    def __init__(self, lib: Any, provider: Provider) -> None:
        self.lib, self.provider = lib, provider
        self._scans: dict[bytes, tuple[list[tuple[str, int]], int]] = {}
        P, G, W, U32, U64, V = (ctypes.POINTER(CallbackData), ctypes.POINTER(Guid), ctypes.c_wchar_p, ctypes.c_uint32,
                                ctypes.c_uint64, ctypes.c_void_p)
        lib.PrjFileNameMatch.argtypes, lib.PrjFileNameMatch.restype = [W, W], ctypes.c_ubyte
        lib.PrjFileNameCompare.argtypes, lib.PrjFileNameCompare.restype = [W, W], ctypes.c_int
        lib.PrjFillDirEntryBuffer.argtypes, lib.PrjFillDirEntryBuffer.restype = [W, ctypes.POINTER(BasicInfo), V], HRESULT
        lib.PrjWritePlaceholderInfo.argtypes, lib.PrjWritePlaceholderInfo.restype = [V, W, ctypes.POINTER(PlaceholderInfo), U32], HRESULT
        lib.PrjAllocateAlignedBuffer.argtypes, lib.PrjAllocateAlignedBuffer.restype = [V, ctypes.c_size_t], V
        lib.PrjFreeAlignedBuffer.argtypes, lib.PrjFreeAlignedBuffer.restype = [V], None
        lib.PrjWriteFileData.argtypes, lib.PrjWriteFileData.restype = [V, G, V, U64, U32], HRESULT

        class Table(ctypes.Structure):
            _fields_ = [(name, ctypes.c_void_p) for name in ("Start", "End", "Get", "Placeholder", "FileData", "QueryName",
                                                             "Notify", "Cancel")]

        cb = ctypes.WINFUNCTYPE
        kinds = {"Start": (cb(HRESULT, P, G), self.start), "End": (cb(HRESULT, P, G), self.end),
                 "Get": (cb(HRESULT, P, G, W, V), self.get), "Placeholder": (cb(HRESULT, P), self.placeholder),
                 "FileData": (cb(HRESULT, P, U64, U32), self.file_data),
                 "Notify": (cb(HRESULT, P, ctypes.c_ubyte, U32, W, V), self.notification)}  # type: dict[str, tuple[Any, Callable[..., int]]]
        self.keep = {name: kind(self._guarded(function)) for name, (kind, function) in kinds.items()}
        self.table = Table(**{name: ctypes.cast(callback, V) for name, callback in self.keep.items()})

    def compile(self, host: Any, core: Any) -> int:
        """Puts the compiled listing and placeholder callbacks in front of these; returns the number ProjFS must hand back
        to them as the instance context."""
        def address(function: Any) -> int:
            return ctypes.cast(function, ctypes.c_void_p).value or 0

        fallbacks = {name: address(self.keep[name]) for name in ("End", "Get", "Placeholder")}
        functions = {name: address(getattr(self.lib, f"Prj{name}"))
                     for name in ("FileNameMatch", "FileNameCompare", "FillDirEntryBuffer", "WritePlaceholderInfo")}
        number, made = core.projfs_attach(host.table, host.index, to_filetime(host.tree.timestamp),
                                          getattr(host, "archives", None) is None, fallbacks, functions)
        for name, entry in made.items():
            setattr(self.table, name, entry)
        self.provider.compiled = (core, int(number))
        return int(number)

    def _guarded(self, function: Callable[..., int]) -> Callable[..., int]:
        def call(*args: Any) -> int:
            self.provider.last_call = time.monotonic()
            try:
                return function(*args)
            except BaseException as exc:  # a callback must never raise into Windows: it becomes an HRESULT
                return status_of(exc)
        return call

    def start(self, data: Any, enumeration: Any) -> int:
        self._scans.pop(bytes(enumeration.contents.bytes), None)
        return S_OK

    end = start

    def get(self, data: Any, enumeration: Any, expression: str | None, buffer: Any) -> int:
        key = bytes(enumeration.contents.bytes)
        if key not in self._scans or data.contents.Flags & RESTART_SCAN:
            pattern = expression or "*"
            self._scans[key] = (self.provider.entries(data.contents.FilePathName, lambda n: bool(self.lib.PrjFileNameMatch(n, pattern)),
                                                      self.lib.PrjFileNameCompare), 0)
        entries, at = self._scans[key]
        added = 0
        while at < len(entries):
            name, ino = entries[at]
            info = self.provider.basic(ino)
            result = self.lib.PrjFillDirEntryBuffer(name, ctypes.byref(info), buffer)
            if result != S_OK:
                if added or result != INSUFFICIENT_BUFFER:
                    break
                return int(result)
            at, added = at + 1, added + 1
            if data.contents.Flags & SINGLE_ENTRY:
                break
        self._scans[key] = (entries, at)
        return S_OK

    def placeholder(self, data: Any) -> int:
        self.provider.refuse_while_draining()
        own, ino = self.provider.find(data.contents.FilePathName)
        info = PlaceholderInfo()
        info.FileBasicInfo = self.provider.basic(ino)
        return int(self.lib.PrjWritePlaceholderInfo(data.contents.Context, own, ctypes.byref(info), ctypes.sizeof(info)))

    def file_data(self, data: Any, offset: int, length: int) -> int:
        path, context = data.contents.FilePathName, data.contents.Context
        stream = Guid.from_buffer_copy(data.contents.DataStreamId)
        buffer = self.lib.PrjAllocateAlignedBuffer(context, min(length, CHUNK))
        if not buffer:
            return _win32(14)  # out of memory
        try:
            done = 0
            while done < length:
                block = self.provider.read(path, offset + done, min(length - done, CHUNK))
                if not block:
                    return FAILED
                ctypes.memmove(buffer, block, len(block))
                result = self.lib.PrjWriteFileData(context, ctypes.byref(stream), buffer, offset + done, len(block))
                if result != S_OK:
                    return int(result)
                done += len(block)
        finally:
            self.lib.PrjFreeAlignedBuffer(buffer)
        return S_OK

    def notification(self, data: Any, _directory: int, kind: int, _destination: str | None, _parameters: Any) -> int:
        return self.provider.notify(data.contents.FilePathName, kind)

"""Windows adapter on Dokany 2.x (loaded at run time with ctypes; nothing is linked or bundled). Shows a pinned snapshot as a
folder, read-only, or writable through the overlay. Struct layouts follow dokan.h of Dokany 2.3."""
from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from ctypes import wintypes
from pathlib import Path
from typing import Any

from av_driver import errors
from av_driver.core import nativecore
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fs import fastpath
from av_driver.fs.host import MountHost
from av_driver.fs.tree import DIR, ROOT

DOKAN_VERSION = 231
TIMEOUT_MS = 30_000  # how long Dokany waits for one request before it gives up on it
RESET_EVERY = 5.0  # seconds: a read still waiting this long is announced to Dokany again
OPT_ALT_STREAM, OPT_WRITE_PROTECT, OPT_MOUNT_MANAGER, OPT_CURRENT_SESSION = 1 << 2, 1 << 3, 1 << 6, 1 << 7
STREAM = "av.provenance"  # `FILE:av.provenance` names where the file's bytes came from
ATTR_READONLY, ATTR_DIRECTORY, ATTR_NORMAL = 0x1, 0x10, 0x80
FILE_SUPERSEDE, FILE_OPEN, FILE_CREATE, FILE_OPEN_IF, FILE_OVERWRITE, FILE_OVERWRITE_IF = range(6)
FILE_DIRECTORY_FILE, FILE_NON_DIRECTORY_FILE = 0x1, 0x40
WRITE_ACCESS = 0x2 | 0x4 | 0x40000000 | 0x10000000  # FILE_WRITE_DATA, FILE_APPEND_DATA, GENERIC_WRITE, GENERIC_ALL
EPOCH_DELTA = 11_644_473_600
O_WRITE, O_TRUNC = 0o2, 0o1000

STATUS = {name: (code if code < 0x80000000 else code - (1 << 32)) for name, code in {
    "STATUS_SUCCESS": 0, "STATUS_OBJECT_NAME_NOT_FOUND": 0xC0000034, "STATUS_OBJECT_NAME_COLLISION": 0xC0000035,
    "STATUS_ACCESS_DENIED": 0xC0000022, "STATUS_FILE_IS_A_DIRECTORY": 0xC00000BA, "STATUS_NOT_A_DIRECTORY": 0xC0000103,
    "STATUS_MEDIA_WRITE_PROTECTED": 0xC00000A2, "STATUS_DIRECTORY_NOT_EMPTY": 0xC0000101, "STATUS_FILE_CORRUPT_ERROR": 0xC0000102,
    "STATUS_DISK_FULL": 0xC000007F, "STATUS_NETWORK_UNREACHABLE": 0xC000023C, "STATUS_QUOTA_EXCEEDED": 0xC0000044,
    "STATUS_INVALID_PARAMETER": 0xC000000D, "STATUS_NOT_IMPLEMENTED": 0xC0000002, "STATUS_UNSUCCESSFUL": 0xC0000001,
    "STATUS_OBJECT_NAME_INVALID": 0xC0000033}.items()}


def status_of(error: BaseException) -> int:
    """The NTSTATUS a failure becomes: the error table's name for a Driver reason, a plain failure for anything else (never data)."""
    reason = getattr(error, "reason", None)
    name = errors.ntstatus_name(reason) if reason in errors.TABLE else None
    if name is None and isinstance(error, DriverError):
        name = {"switched_off": "STATUS_ACCESS_DENIED", "mount_failed": "STATUS_ACCESS_DENIED", "validation": "STATUS_INVALID_PARAMETER"}.get(error.reason)
    return STATUS.get(name or "STATUS_UNSUCCESSFUL", STATUS["STATUS_UNSUCCESSFUL"])


def to_filetime(seconds: float) -> int:
    return int((seconds + EPOCH_DELTA) * 10_000_000)


def parts_of(path: str) -> list[str]:
    return [p for p in path.replace("\\", "/").split("/") if p]


def resolve(host: MountHost, path: str) -> int:
    """The inode of a Windows path. Names match exactly first, then ignoring case (Windows folders are case-insensitive)."""
    ino = ROOT
    parts = parts_of(path)
    stream = ""
    if parts and ":" in parts[-1]:
        parts[-1], _, stream = parts[-1].partition(":")
    for part in parts:
        try:
            ino = host.lookup(ino, part)
        except DriverError:
            folded = part.casefold()
            match = [i for n, i, _k in host.readdir(ino) if n.casefold() == folded]
            if not match:
                raise
            ino = match[0]
    if stream not in ("", ":$DATA"):
        if stream.removesuffix(":$DATA").casefold() != STREAM:
            raise DriverError("not_found", f"there is no stream {stream!r}")
        ino = host.provenance_stream(ino)
    return ino


def split(host: MountHost, path: str) -> tuple[int, str]:
    parts = parts_of(path)
    if not parts:
        raise DriverError("validation", "the root has no parent")
    return resolve(host, "/".join(parts[:-1])), parts[-1]


class FileInfo(ctypes.Structure):
    _fields_ = [("Context", ctypes.c_uint64), ("DokanContext", ctypes.c_uint64), ("DokanOptions", ctypes.c_void_p),
                ("ProcessingContext", ctypes.c_void_p), ("ProcessId", ctypes.c_uint32), ("IsDirectory", ctypes.c_ubyte),
                ("DeletePending", ctypes.c_ubyte), ("PagingIo", ctypes.c_ubyte), ("SynchronousIo", ctypes.c_ubyte),
                ("Nocache", ctypes.c_ubyte), ("WriteToEndOfFile", ctypes.c_ubyte)]


def mount_options(host: Any) -> int:
    """Without `OPT_CURRENT_SESSION` every user of the computer sees the mount (`--system`)."""
    session = 0 if getattr(host, "shared", False) else OPT_CURRENT_SESSION
    return OPT_MOUNT_MANAGER | session | OPT_ALT_STREAM | (0 if getattr(host, "writable", False) else OPT_WRITE_PROTECT)


class Options(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_ushort), ("SingleThread", ctypes.c_ubyte), ("Options", ctypes.c_uint32),
                ("GlobalContext", ctypes.c_uint64), ("MountPoint", ctypes.c_wchar_p), ("UNCName", ctypes.c_wchar_p),
                ("Timeout", ctypes.c_uint32), ("AllocationUnitSize", ctypes.c_uint32), ("SectorSize", ctypes.c_uint32),
                ("VolumeSecurityDescriptorLength", ctypes.c_uint32), ("VolumeSecurityDescriptor", ctypes.c_char * 4096)]


class ByHandle(ctypes.Structure):
    _fields_ = [("dwFileAttributes", ctypes.c_uint32), ("ftCreationTime", wintypes.FILETIME), ("ftLastAccessTime", wintypes.FILETIME),
                ("ftLastWriteTime", wintypes.FILETIME), ("dwVolumeSerialNumber", ctypes.c_uint32), ("nFileSizeHigh", ctypes.c_uint32),
                ("nFileSizeLow", ctypes.c_uint32), ("nNumberOfLinks", ctypes.c_uint32), ("nFileIndexHigh", ctypes.c_uint32),
                ("nFileIndexLow", ctypes.c_uint32)]


def _filetime(target: Any, seconds: float) -> None:
    value = to_filetime(seconds)
    target.dwLowDateTime, target.dwHighDateTime = value & 0xFFFFFFFF, value >> 32


class Waiting:
    """Reads that still wait for their data. Dokany is told again that they are alive, so that a slow registry does not make
    it give up on them; how long a read may wait without progress is the download's own deadline."""

    def __init__(self, reset: Callable[[Any], Any] | None, every: float = RESET_EVERY) -> None:
        self._reset, self.every = reset, every
        self._lock = threading.Lock()  # held while Dokany is told: a request that ended must not be touched any more
        self._open: dict[int, tuple[float, Any]] = {}
        self._thread: threading.Thread | None = None

    @contextlib.contextmanager
    def held(self, info: Any) -> Iterator[None]:
        if self._reset is None:
            yield
            return
        with self._lock:
            key = id(info)
            self._open[key] = (time.monotonic(), info)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="av-driver-waiting")
                self._thread.start()
        try:
            yield
        finally:
            with self._lock:
                self._open.pop(key, None)

    def tick(self, now: float) -> None:
        with self._lock:
            for since, info in self._open.values():
                if self._reset is not None and now - since >= self.every:
                    self._reset(info)

    def _run(self) -> None:
        while True:
            time.sleep(self.every)
            with self._lock:
                if not self._open:  # nothing waits: no thread is kept for it
                    self._thread = None
                    return
            self.tick(time.monotonic())


def operations_for(host: MountHost, ready: Callable[[], None], load: Any = None,
                   reset: Callable[[Any], Any] | None = None) -> Any:
    """The DOKAN_OPERATIONS struct (plus the references that keep its callbacks alive) serving `host`. `load` is `ctypes.WinDLL`
    or a test double with the same call shape."""
    w = ctypes.WINFUNCTYPE
    P = ctypes.POINTER(FileInfo)
    LL, U32, W, S = ctypes.c_int64, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_long
    native = getattr(host, "contexts", None)  # a `NativeHost`: the handle itself is the context number
    contexts: Any = {} if native is None else native
    counter = [0]
    lock = threading.Lock()
    writable = bool(getattr(host, "writable", False))
    waiting = Waiting(reset)

    def guarded(call: Callable[[], int]) -> int:
        try:
            return call()
        except BaseException as exc:  # a callback must never raise into Dokan: it becomes an error status
            return status_of(exc)

    def put(handle: int) -> int:
        if native is not None:
            return handle
        with lock:
            counter[0] += 1
            contexts[counter[0]] = handle
            return counter[0]

    def handle_of(info: Any) -> int | None:
        return contexts.get(info.contents.Context)

    def opened(handle: int, info: Any) -> int:
        host.opened_by(handle, info.contents.ProcessId)
        return handle

    def create(name: str, _sec: Any, access: int, _attrs: int, _share: int, disposition: int, options: int, info: Any) -> int:
        def go() -> int:
            wants_write = bool(access & WRITE_ACCESS)
            creating = disposition in (FILE_CREATE, FILE_OPEN_IF, FILE_OVERWRITE_IF, FILE_SUPERSEDE)
            try:
                ino = resolve(host, name)
            except DriverError:
                if disposition in (FILE_OPEN, FILE_OVERWRITE):
                    return STATUS["STATUS_OBJECT_NAME_NOT_FOUND"]
                parent, leaf = split(host, name)
                if options & FILE_DIRECTORY_FILE:
                    host.mkdir(parent, leaf)
                    info.contents.IsDirectory = 1
                else:
                    info.contents.Context = put(opened(host.create(parent, leaf), info))
                return STATUS["STATUS_SUCCESS"]
            kind = host.getattr(ino).kind
            if kind == DIR:
                if options & FILE_NON_DIRECTORY_FILE:
                    return STATUS["STATUS_FILE_IS_A_DIRECTORY"]
                info.contents.IsDirectory = 1
                return STATUS["STATUS_OBJECT_NAME_COLLISION"] if disposition == FILE_CREATE else STATUS["STATUS_SUCCESS"]
            if options & FILE_DIRECTORY_FILE:
                return STATUS["STATUS_NOT_A_DIRECTORY"]
            if disposition == FILE_CREATE:
                return STATUS["STATUS_OBJECT_NAME_COLLISION"]
            truncating = disposition in (FILE_SUPERSEDE, FILE_OVERWRITE, FILE_OVERWRITE_IF)
            if (wants_write or truncating) and not writable:
                return STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
            flags = (O_WRITE if wants_write or truncating else 0) | (O_TRUNC if truncating else 0)
            info.contents.Context = put(opened(host.open(ino, flags), info))
            return STATUS["STATUS_OBJECT_NAME_COLLISION"] if disposition in (FILE_OPEN_IF, FILE_OVERWRITE_IF) and creating else 0
        return guarded(go)

    def cleanup(name: str, info: Any) -> None:
        handle = contexts.get(info.contents.Context)
        if handle is not None:
            host.quiesce(handle)
        try:
            if info.contents.DeletePending:
                parent, leaf = split(host, name)
                (host.rmdir if info.contents.IsDirectory else host.unlink)(parent, leaf)
        except BaseException:  # nothing to report to: the delete was checked when it was requested
            pass

    def close(_name: str, info: Any) -> None:
        if host.fast is not None:
            host.fast.drop(info.contents.Context)
        handle = contexts.pop(info.contents.Context, None)
        if handle is not None:
            host.release(handle)
        info.contents.Context = 0

    def read(name: str, buffer: Any, length: int, done: Any, offset: int, info: Any) -> int:
        def go() -> int:
            handle = handle_of(info)
            temp = None
            if handle is None:
                temp = handle = host.open(resolve(host, name))
            fast = None if temp is not None else host.fast
            try:
                if fast is not None:
                    fast.before(info.contents.Context)
                with waiting.held(info):
                    data = host.read(handle, offset, length)
                if fast is not None:
                    fast.after(info.contents.Context, handle, offset, len(data))
            finally:
                if temp is not None:
                    host.release(temp)
            ctypes.memmove(buffer, data, len(data))
            done[0] = len(data)
            return 0
        return guarded(go)

    def write(name: str, buffer: Any, length: int, done: Any, offset: int, info: Any) -> int:
        def go() -> int:
            handle = handle_of(info)
            if handle is None:
                return STATUS["STATUS_ACCESS_DENIED"]
            at = host.getattr(resolve(host, name)).size if info.contents.WriteToEndOfFile else offset
            done[0] = host.write(handle, at, ctypes.string_at(buffer, length))
            return 0
        return guarded(go)

    def flush(_name: str, info: Any) -> int:
        def go() -> int:
            handle = handle_of(info)
            if handle is not None and writable:
                host.fsync(handle)
            return 0
        return guarded(go)

    def information(name: str, out: Any, _info: Any) -> int:
        def go() -> int:
            stat = host.getattr(resolve(host, name))
            out.contents.dwFileAttributes = ATTR_DIRECTORY if stat.kind == DIR else (ATTR_NORMAL if writable else ATTR_READONLY)
            for field in ("ftCreationTime", "ftLastAccessTime", "ftLastWriteTime"):
                _filetime(getattr(out.contents, field), stat.mtime)
            out.contents.nFileSizeHigh, out.contents.nFileSizeLow = stat.size >> 32, stat.size & 0xFFFFFFFF
            out.contents.nNumberOfLinks, out.contents.nFileIndexLow = 1, stat.ino & 0xFFFFFFFF
            return 0
        return guarded(go)

    FillT = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(wintypes.WIN32_FIND_DATAW), P)

    def find(name: str, fill: Any, info: Any) -> int:
        def go() -> int:
            filler = FillT(fill)
            for entry, ino, kind in host.readdir(resolve(host, name)):
                stat = host.getattr(ino)
                data = wintypes.WIN32_FIND_DATAW()
                data.cFileName = entry[:259]
                data.dwFileAttributes = ATTR_DIRECTORY if kind == DIR else (ATTR_NORMAL if writable else ATTR_READONLY)
                for field in ("ftCreationTime", "ftLastAccessTime", "ftLastWriteTime"):
                    _filetime(getattr(data, field), stat.mtime)
                data.nFileSizeHigh, data.nFileSizeLow = stat.size >> 32, stat.size & 0xFFFFFFFF
                filler(ctypes.byref(data), info)
            return 0
        return guarded(go)

    def ok(*_args: Any) -> int:
        return 0

    def check_delete(name: str, _info: Any) -> int:
        def go() -> int:
            if not writable:
                return STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
            resolve(host, name)
            return 0
        return guarded(go)

    def check_rmdir(name: str, _info: Any) -> int:
        def go() -> int:
            if not writable:
                return STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
            return STATUS["STATUS_DIRECTORY_NOT_EMPTY"] if host.readdir(resolve(host, name)) else 0
        return guarded(go)

    def move(name: str, new: str, replace: int, _info: Any) -> int:
        def go() -> int:
            if not writable:
                return STATUS["STATUS_MEDIA_WRITE_PROTECTED"]
            source = resolve(host, name)
            try:
                target = resolve(host, new)
            except DriverError:
                target = source
            if target != source and not replace:  # the same file under another case is a rename, not a collision
                return STATUS["STATUS_OBJECT_NAME_COLLISION"]
            old_parent, old_leaf = split(host, name)
            new_parent, new_leaf = split(host, new)
            if target != source:  # names that differ only in case are one name here: the other spelling goes away
                for leaf, ino, _kind in host.readdir(new_parent):
                    if ino == target and leaf != new_leaf:
                        host.unlink(new_parent, leaf)
            host.rename(old_parent, old_leaf, new_parent, new_leaf)
            return 0
        return guarded(go)

    def set_end(name: str, size: int, _info: Any) -> int:
        def go() -> int:
            host.truncate(resolve(host, name), size)
            return 0
        return guarded(go)

    def disk_free(free: Any, total: Any, free_total: Any, _info: Any) -> int:
        space = shutil.disk_usage(getattr(host, "root", os.getcwd())) if writable else None
        free[0] = space.free if space else 0
        total[0] = space.total if space else host.total_size()
        free_total[0] = free[0]
        return 0

    def volume(name_buf: Any, name_size: int, serial: Any, max_len: Any, flags: Any, fs_buf: Any, fs_size: int, _info: Any) -> int:
        label, fs_name = "Aether-Vault", "AVFS"
        ctypes.memmove(name_buf, (label + "\0").encode("utf-16-le"), min(name_size * 2, (len(label) + 1) * 2))
        ctypes.memmove(fs_buf, (fs_name + "\0").encode("utf-16-le"), min(fs_size * 2, (len(fs_name) + 1) * 2))
        serial[0], max_len[0] = 0x41564653, 255
        flags[0] = 0x1 | 0x2 | 0x4 | (0 if writable else 0x80000)  # case preserved/sensitive search, unicode, read-only volume
        return 0

    def mounted(_point: str, _info: Any) -> int:
        ready()
        return 0

    table = [
        ("ZwCreateFile", w(S, W, ctypes.c_void_p, U32, U32, U32, U32, U32, P), create),
        ("Cleanup", w(None, W, P), cleanup),
        ("CloseFile", w(None, W, P), close),
        ("ReadFile", w(S, W, ctypes.c_void_p, U32, ctypes.POINTER(U32), LL, P), read),
        ("WriteFile", w(S, W, ctypes.c_void_p, U32, ctypes.POINTER(U32), LL, P), write),
        ("FlushFileBuffers", w(S, W, P), flush),
        ("GetFileInformation", w(S, W, ctypes.POINTER(ByHandle), P), information),
        ("FindFiles", w(S, W, ctypes.c_void_p, P), find),
        ("FindFilesWithPattern", None, None),
        ("SetFileAttributes", w(S, W, U32, P), ok),
        ("SetFileTime", w(S, W, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, P), ok),
        ("DeleteFile", w(S, W, P), check_delete),
        ("DeleteDirectory", w(S, W, P), check_rmdir),
        ("MoveFile", w(S, W, W, ctypes.c_int, P), move),
        ("SetEndOfFile", w(S, W, LL, P), set_end),
        ("SetAllocationSize", w(S, W, LL, P), ok),
        ("LockFile", None, None),
        ("UnlockFile", None, None),
        ("GetDiskFreeSpace", w(S, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64), P), disk_free),
        ("GetVolumeInformation", w(S, ctypes.c_void_p, U32, ctypes.POINTER(U32), ctypes.POINTER(U32), ctypes.POINTER(U32), ctypes.c_void_p, U32, P), volume),
        ("Mounted", w(S, W, P), mounted),
        ("Unmounted", None, None),
        ("GetFileSecurity", None, None),
        ("SetFileSecurity", None, None),
        ("FindStreams", None, None),
    ]
    fields = [(name, kind if kind is not None else ctypes.c_void_p) for name, kind, _fn in table]

    class Operations(ctypes.Structure):
        _fields_ = fields

    operations = Operations()
    keep = []
    for name, kind, function in table:
        if kind is not None and function is not None:
            callback = kind(function)  # type: ignore[call-overload]
            keep.append(callback)
            setattr(operations, name, callback)
    return operations, keep


COMPILED = ("ZwCreateFile", "Cleanup", "CloseFile", "GetFileInformation", "FindFiles")


def attach(operations: Any, host: Any, module: Any, number: int) -> None:
    """Puts the compiled callbacks of a `NativeHost` in front of the Python ones, which stay as their fallback. `number` is
    the mount's number in the compiled core, which Dokany carries in `GlobalContext`."""
    kinds = dict(operations._fields_)
    fallbacks = {name: ctypes.cast(getattr(operations, name), ctypes.c_void_p).value or 0 for name in COMPILED}
    for name, address in module.dokan_attach(number, host.table, host.index, to_filetime(host.tree.timestamp),
                                             host.archives is None, host.writable, fallbacks).items():
        setattr(operations, name, kinds[name](address))


class Libraries:
    """One copy of `dokan2.dll` for each mount that is up at the same time. Dokany 2.3 answers only the first mount of a loaded
    library while its several pull threads run (every later one gets "invalid parameter"), so each further concurrent mount
    loads its own copy, kept in the Driver's folder, and a copy is used again when its mount has ended."""

    def __init__(self, source: Path, folder: Callable[[], Path], load: Callable[[str], Any]) -> None:
        self.source, self.folder, self.load = source, folder, load
        self._lock = threading.Lock()
        self._free: list[Any] = []
        self._made = 0

    def take(self) -> Any:
        with self._lock:
            if self._free:
                return self._free.pop()
            number = self._made
            library = self.load(str(self.source) if not number else str(self._copy(number)))
            self._made += 1
            return library

    def give(self, library: Any) -> None:
        with self._lock:
            self._free.append(library)

    def _copy(self, number: int) -> Path:
        target = self.folder() / f"dokan2-{number}.dll"
        content = self.source.read_bytes()
        if not target.is_file() or target.read_bytes() != content:  # another runtime may have it loaded: then it is equal
            target.parent.mkdir(parents=True, exist_ok=True)
            fresh = target.with_name(f"{target.name}.{os.getpid()}")
            fresh.write_bytes(content)
            fresh.replace(target)
        return target


def system_library() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "dokan2.dll"


_libraries = Libraries(system_library(), lambda: driver_home() / "lib",
                       lambda path: ctypes.WinDLL(path))  # type: ignore[attr-defined, unused-ignore]


class DokanAdapter:
    name = "dokany"
    naming = "windows"

    def __init__(self) -> None:
        self._handles: dict[str, Any] = {}

    def available(self) -> bool:
        if sys.platform != "win32":
            return False
        return system_library().is_file()

    def serve(self, host: MountHost, point: str, ready: Callable[[], None]) -> None:  # pragma: no cover - needs the Dokan driver; run by the Windows mount tests
        lib = _libraries.take()
        lib.DokanInit()
        compiled, number = None, 0
        options = Options()
        try:
            lib.DokanResetTimeout.argtypes = [ctypes.c_uint32, ctypes.POINTER(FileInfo)]
            operations, keep = operations_for(host, ready, reset=lambda info: lib.DokanResetTimeout(TIMEOUT_MS, info))
            options.Version = DOKAN_VERSION
            options.Options = mount_options(host)
            options.MountPoint = point
            module = fastpath.native()
            if module is not None:
                host.fast = fastpath.FastPath(host, module, ctypes.cast(operations.ReadFile, ctypes.c_void_p).value or 0)
                options.GlobalContext = host.fast.mount
                operations.ReadFile = dict(operations._fields_)["ReadFile"](module.dokan_read_address())
            compiled = nativecore.core() if hasattr(host, "table") else None
            if compiled is not None:
                if host.fast is None:  # the compiled read path is off: the mount still needs a number
                    number = options.GlobalContext = compiled.mount(0)
                attach(operations, host, compiled, options.GlobalContext)
            options.Timeout = TIMEOUT_MS
            options.AllocationUnitSize = options.SectorSize = 4096
            instance = ctypes.c_void_p()
            lib.DokanCreateFileSystem.argtypes = [ctypes.POINTER(Options), ctypes.POINTER(type(operations)), ctypes.POINTER(ctypes.c_void_p)]
            result = lib.DokanCreateFileSystem(ctypes.byref(options), ctypes.byref(operations), ctypes.byref(instance))
            if result != 0:
                raise DriverError("mount_failed", f"Dokany refused the mount (code {result})")
            self._handles[point] = instance
            lib.DokanWaitForFileSystemClosed(instance, 0xFFFFFFFF)
            lib.DokanCloseHandle(instance)
            del keep
        finally:
            if compiled is not None:
                compiled.dokan_detach(options.GlobalContext)
                if number:
                    compiled.unmount(number)
            if host.fast is not None:
                host.fast.close()
            lib.DokanShutdown()
            _libraries.give(lib)

    def unmount(self, point: str) -> None:  # pragma: no cover - needs a real mount
        lib = ctypes.WinDLL("dokan2.dll")
        lib.DokanRemoveMountPoint.argtypes = [ctypes.c_wchar_p]
        lib.DokanRemoveMountPoint(point)
        time.sleep(0)

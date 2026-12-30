"""Linux (and, as the base of `macos.py`, macOS) adapter on libfuse3, loaded at run time by `mfusepy`. Read-only, `nosuid,nodev`."""
from __future__ import annotations

import ctypes
import errno
import json
import os
import stat
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from av_driver import errors
from av_driver.errors import DriverError
from av_driver.core import nativecore
from av_driver.fs import fastpath
from av_driver.fs.host import MountHost
from av_driver.fs.passthrough import Passthrough
from av_driver.fs.tree import DIR, ROOT


def cache_options(host: Any, library: str = "") -> dict[str, bool]:
    """A read-only mount's content never changes, so the kernel may keep what it has read (`auto_cache` drops a file whose size or
    date differs, as a provenance page's does). Not where every open must be checked again, and not where files are written."""
    # FUSE-T is an NFS client: it believes a cached "no such file" until the folder's attributes expire, so a restore point
    # or an incoming change would stay invisible for seconds. `library` is the FUSE library in use.
    if "fuse-t" in library and getattr(host, "writable", False):
        return {"noattrcache": True}
    # A file the kernel reads itself may not also be kept by it: the two exclude each other.
    keep = not (getattr(host, "writable", False) or getattr(host, "every_open", False) or getattr(host, "passthrough", None))
    return {"auto_cache": True} if keep else {}


def errno_of(error: BaseException) -> int:
    """The POSIX error a failure becomes: the table's name for a Driver reason, EIO for anything else (never a different file)."""
    reason = getattr(error, "reason", None)
    name = errors.errno_name(reason) if reason in errors.TABLE else None
    if name is None and isinstance(error, DriverError) and error.reason in ("switched_off", "mount_failed"):
        name = "ENOTCONN"
    return getattr(errno, name) if name else errno.EIO


def resolve(host: MountHost, path: str) -> int:
    """The inode of an absolute mount path; every component goes through the immutable tree, so `..` and links cannot escape."""
    ino = ROOT
    for part in [p for p in path.split("/") if p]:
        ino = host.lookup(ino, part)
    return ino


def build_operations(host: MountHost) -> Any:
    """The `mfusepy.Operations` object serving `host`. Imported lazily: the Driver works without FUSE installed."""
    import mfusepy

    def caller() -> int:
        """The process asking, as libfuse knows it."""
        context = getattr(mfusepy, "fuse_get_context", None)
        return int(context()[2]) if context is not None else 0

    class Avfs(mfusepy.Operations):  # type: ignore[misc]
        use_ns = True

        def __init__(self) -> None:
            self.uid: int = getattr(os, "getuid", lambda: 0)()
            self.gid: int = getattr(os, "getgid", lambda: 0)()

        def _wrap(self, call: Any) -> Any:
            try:
                return call()
            except mfusepy.FuseOSError:
                raise
            except Exception as exc:
                raise mfusepy.FuseOSError(errno_of(exc)) from exc

        def getattr(self, path: str, fh: Any = None) -> dict[str, Any]:
            def go() -> dict[str, Any]:
                s = host.getattr(resolve(host, path))
                mode = (stat.S_IFDIR if s.kind == DIR else stat.S_IFREG) | s.mode
                return {"st_mode": mode, "st_nlink": s.nlink, "st_size": s.size, "st_mtime": int(s.mtime * 1e9), "st_atime": int(s.mtime * 1e9),
                        "st_ctime": int(s.mtime * 1e9), "st_uid": self.uid, "st_gid": self.gid}
            result: dict[str, Any] = self._wrap(go)
            return result

        def readdir(self, path: str, fh: Any = None) -> Iterator[Any]:
            entries = self._wrap(lambda: host.readdir(resolve(host, path)))
            yield "."
            yield ".."
            for name, _ino, kind in entries:  # with its type, so that a scan needs no `stat` for each name
                yield name, {"st_mode": stat.S_IFDIR if kind == DIR else stat.S_IFREG}, 0

        def open(self, path: str, flags: int) -> int:
            handle = int(self._wrap(lambda: host.open(resolve(host, path), flags)))
            host.opened_by(handle, caller())
            return handle

        def init_with_config(self, conn: Any, config: Any) -> None:
            if host.passthrough is not None:
                host.passthrough.device = accept_passthrough(mfusepy, conn)

        def read(self, path: str, size: int, offset: int, fh: int) -> bytes:
            fast = host.fast
            if fast is not None:
                fast.before(fh)
            data = bytes(self._wrap(lambda: host.read(fh, offset, size)))
            if fast is not None:
                fast.after(fh, fh, offset, len(data))
            return data

        def _attributes(self, path: str) -> dict[str, bytes]:
            ino = resolve(host, path)
            if host.getattr(ino).kind == DIR:
                return {}
            found = host.provenance_of(ino)
            values = {"user.av.commit": found["commit"], "user.av.object": found.get("object", "")}
            attributes = {name: str(value).encode() for name, value in values.items() if value}
            attributes["user.av.provenance"] = json.dumps(found).encode()
            return attributes

        def listxattr(self, path: str) -> list[str]:
            return list(self._wrap(lambda: self._attributes(path)))

        def getxattr(self, path: str, name: str, position: int = 0) -> bytes:
            found = self._wrap(lambda: self._attributes(path))
            if name not in found:
                raise mfusepy.FuseOSError(errno.ENODATA)
            return bytes(found[name][position:])

        def release(self, path: str, fh: int) -> int:
            if host.fast is not None:
                host.fast.drop(fh)
            if host.passthrough is not None:
                host.passthrough.closed(fh)
            host.release(fh)
            return 0

        def statfs(self, path: str) -> dict[str, int]:
            return {"f_bsize": 4096, "f_frsize": 4096, "f_blocks": 0, "f_bfree": 0, "f_bavail": 0, "f_files": host.entry_count(),
                    "f_ffree": 0, "f_namemax": 255}

        def _split(self, path: str) -> tuple[int, str]:
            head, _, tail = path.rpartition("/")
            return resolve(host, head), tail

        def create(self, path: str, mode: int, fi: Any = None) -> int:
            def go() -> int:
                parent, name = self._split(path)
                return host.create(parent, name, mode)
            result: int = self._wrap(go)
            return result

        def write(self, path: str, data: bytes, offset: int, fh: int) -> int:
            return int(self._wrap(lambda: host.write(fh, offset, bytes(data))))

        def truncate(self, path: str, length: int, fh: Any = None) -> None:
            self._wrap(lambda: host.truncate(resolve(host, path), length))

        def unlink(self, path: str) -> None:
            self._wrap(lambda: host.unlink(*self._split(path)))

        def mkdir(self, path: str, mode: int) -> None:
            self._wrap(lambda: host.mkdir(*self._split(path)))

        def rmdir(self, path: str) -> None:
            self._wrap(lambda: host.rmdir(*self._split(path)))

        def rename(self, old: str, new: str) -> None:
            self._wrap(lambda: host.rename(*self._split(old), *self._split(new)))

        def chmod(self, path: str, mode: int) -> None:
            self._wrap(lambda: host.chmod(resolve(host, path), mode))

        def fsync(self, path: str, datasync: int, fh: int) -> None:
            self._wrap(lambda: host.fsync(fh))

        def flush(self, path: str, fh: int) -> None:
            return None

        def utimens(self, path: str, times: Any = None) -> None:
            return None  # times of upper files follow their writes; a program setting them is accepted and ignored

        def _refuse(self, *_args: Any, **_kwargs: Any) -> None:
            raise mfusepy.FuseOSError(errno.EROFS)

        chown = symlink = link = mknod = setxattr = removexattr = _refuse

    return Avfs()


_starting = threading.local()  # the mount whose `fuse_main` this thread is about to enter
_hooked = threading.Lock()


def accept_passthrough(mfusepy: Any, conn: Any) -> int | None:  # pragma: no cover - needs a real mount; the live test
    """Asks the kernel for passthrough while a mount starts, and returns that mount's /dev/fuse, or None."""
    try:
        if not conn.is_capable(mfusepy.FuseCapability.PASSTHROUGH):
            return None
        conn.want_ext |= conn._CAPABILITY_BITS[mfusepy.FuseCapability.PASSTHROUGH]
        fuse3 = ctypes.CDLL(mfusepy._libfuse._name)  # a handle of its own, so that mfusepy's types stay as they are
        fuse3.fuse_get_context.restype = fuse3.fuse_get_session.restype = ctypes.c_void_p
        fuse3.fuse_get_session.argtypes = fuse3.fuse_session_fd.argtypes = [ctypes.c_void_p]
        fuse = ctypes.c_void_p.from_address(fuse3.fuse_get_context()).value  # the first field of `struct fuse_context`
        return int(fuse3.fuse_session_fd(fuse3.fuse_get_session(fuse)))
    except (AttributeError, KeyError, OSError, ValueError):  # an older libfuse or binding
        return None


def with_table(mfusepy: Any, change: Callable[[Any], None]) -> None:
    """Has `change` called with the table of callbacks of the mount this thread starts next. `mfusepy` builds that table
    inside its constructor and hands it straight to `fuse_main`, so it is changed at that call."""
    with _hooked:
        if not getattr(mfusepy.fuse_main_real, "av_hooked", False):
            original = mfusepy.fuse_main_real

            def fuse_main(argc: Any, argv: Any, operations: Any, size: Any, data: Any) -> Any:
                pending = getattr(_starting, "change", None)
                if pending is not None:
                    _starting.change = None
                    pending(operations.contents)
                return original(argc, argv, operations, size, data)

            fuse_main.av_hooked = True  # type: ignore[attr-defined]
            mfusepy.fuse_main_real = fuse_main
    _starting.change = change


def _replace(table: Any, name: str, make: Callable[[Any, Any], Any], keep: list[Any]) -> None:
    """Puts `make(type, original)` in the place of the callback `name`, keeping the original callable."""
    kind = dict(field[:2] for field in type(table)._fields_)[name]
    original = kind(ctypes.cast(getattr(table, name), ctypes.c_void_p).value)
    new = make(kind, original)
    if new is not None:
        # The table holds the only reference to the callback behind `original`, and replacing the field drops it.
        keep.extend((dict(getattr(table, "_objects", None) or {}), original, new))
        setattr(table, name, new)


def with_compiled_metadata(mfusepy: Any, table: Any, host: Any, core: Any, keep: list[Any]) -> None:
    """Puts the compiled callbacks of a mount with an index in front of the Python ones for attributes, listings, opening
    and releasing. They are built for libfuse 3 on Linux and for the version 2 API on macOS; anything else keeps Python's."""
    if getattr(mfusepy, "fuse_version_major", 0) != (2 if sys.platform == "darwin" else 3):
        return
    kinds = dict(field[:2] for field in type(table)._fields_)
    names = ["getattr", "readdir", "open", "release"]
    originals = {name: kinds[name](ctypes.cast(getattr(table, name), ctypes.c_void_p).value) for name in names}
    fallbacks = {name: ctypes.cast(function, ctypes.c_void_p).value or 0 for name, function in originals.items()}
    library = ctypes.CDLL(mfusepy._libfuse._name)  # a handle of its own, so that mfusepy's types stay as they are
    number = host.fast.mount if host.fast is not None else core.mount(0)
    if host.fast is None:
        host.compiled_mount = number  # nothing else would give the number back
    made = core.fuse_attach(number, host.table, host.index, host.tree.timestamp, os.getuid(), os.getgid(),
                            mfusepy.fuse_file_info.fh.offset, getattr(host, "archives", None) is None,
                            bool(getattr(host, "writable", False)),
                            ctypes.cast(library.fuse_get_context, ctypes.c_void_p).value or 0, fallbacks)
    if host.passthrough is not None:  # closing also ends the kernel's own reading, which Python does
        made.pop("release", None)
    keep.append(dict(getattr(table, "_objects", None) or {}))  # the only references to the originals, before they are replaced
    keep.extend(originals.values())
    for name, address in made.items():
        replacement = kinds[name](address)
        keep.append(replacement)
        setattr(table, name, replacement)


def with_compiled_reads(mfusepy: Any, host: MountHost, module: Any, core: Any = None) -> list[Any]:
    """Arranges that the mount this thread starts next hands whole files to the kernel where it may, and answers other
    reads through the compiled path first; `core` adds the compiled callbacks of a mount with an index. Returns a list
    that keeps what the table points at alive while the mount runs."""
    keep: list[Any] = []

    def reads(kind: Any, original: Any) -> Any:
        host.fast = fastpath.FastPath(host, module, ctypes.cast(original, ctypes.c_void_p).value or 0)
        address = module.fuse_read_address(host.fast.mount, mfusepy.fuse_file_info.fh.offset)
        if address:
            return kind(address)
        host.fast.close()  # every entry point is taken: this mount answers in Python only
        host.fast = None
        return None

    def opens(kind: Any, original: Any) -> Any:
        def open_(path: Any, info: Any) -> int:
            result = original(path, info)
            if result == 0 and host.passthrough is not None:
                handle = info.contents.fh
                try:
                    number = host.passthrough.opened(handle)
                except Exception as exc:
                    host.release(handle)
                    return -errno_of(exc)
                if number:
                    info.contents.backing_id = number
            return int(result)

        return kind(open_)

    def change(table: Any) -> None:
        if module is not None:
            _replace(table, "read", reads, keep)
        if core is not None:
            with_compiled_metadata(mfusepy, table, host, core, keep)
        if host.passthrough is not None:
            _replace(table, "open", opens, keep)

    with_table(mfusepy, change)
    return keep


def _run_without_the_lock(command: list[str]) -> None:  # pragma: no cover - needs a real mount
    """Runs a program, quietly, without holding the interpreter lock while it starts. A starting child closes the files it
    inherited; for a file of our own mount the kernel then asks this process, and `subprocess` would keep the lock that
    answering needs until the child has started: both would wait for ever. A call through `ctypes` releases it."""
    libc = ctypes.CDLL(None, use_errno=True)
    words = ["/bin/sh", "-c", 'exec "$0" "$@" >/dev/null 2>&1', *command]
    argv = (ctypes.c_char_p * (len(words) + 1))(*[os.fsencode(word) for word in words], None)
    env = [f"{key}={value}" for key, value in os.environ.items()]
    envp = (ctypes.c_char_p * (len(env) + 1))(*[os.fsencode(entry) for entry in env], None)
    pid = ctypes.c_int()
    failed = libc.posix_spawn(ctypes.byref(pid), argv[0], None, None, argv, envp)
    if failed:
        raise DriverError("mount_failed", f"cannot run {command[0]}: {os.strerror(failed)}")
    os.waitpid(pid.value, 0)


def may_share(uid: int, conf: str = "/etc/fuse.conf") -> bool:
    """Whether this user may mount so that other users (a container) can read: root always, others only when fusermount
    is told to allow it."""
    if uid == 0:
        return True
    try:
        lines = Path(conf).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any(line.strip() == "user_allow_other" for line in lines)


class FuseAdapter:
    name = "fuse3"
    naming = "macos" if sys.platform == "darwin" else "posix"

    def available(self) -> bool:
        import importlib.util

        return importlib.util.find_spec("mfusepy") is not None and (sys.platform == "darwin" or os.path.exists("/dev/fuse"))

    def serve(self, host: MountHost, point: str, ready: Callable[[], None]) -> None:  # pragma: no cover - needs a real FUSE device; run in the Linux container tests
        import mfusepy

        shared = getattr(host, "shared", False)  # containers run as other users
        if shared and sys.platform != "darwin" and not may_share(os.getuid()):
            raise DriverError("mount_failed", "containers read as another user, which needs the line user_allow_other in /etc/fuse.conf")

        ended = threading.Event()

        def watch() -> None:  # for as long as the adapter runs: how long to wait is the manager's decision
            while not ended.is_set():
                if os.path.ismount(point):
                    ready()
                    return
                ended.wait(0.05)

        threading.Thread(target=watch, daemon=True).start()
        module = fastpath.native() if sys.platform.startswith("linux") else None
        writable = getattr(host, "writable", False)
        if host.wants_passthrough and sys.platform.startswith("linux") and not writable:
            host.passthrough = Passthrough(host)
        core = nativecore.core() if hasattr(host, "table") else None
        reads = None if writable else module
        plain = reads is None and host.passthrough is None and core is None
        keep = [] if plain else with_compiled_reads(mfusepy, host, reads, core)
        try:
            mfusepy.FUSE(build_operations(host), point, foreground=True, ro=not getattr(host, "writable", False), nosuid=True,
                         nodev=True, fsname="aether-vault", allow_other=shared, nothreads=False,
                         **cache_options(host, str(getattr(getattr(mfusepy, "_libfuse", None), "_name", ""))))
        finally:
            ended.set()
            _starting.change = None
            if core is not None:
                core.fuse_detach(host.fast.mount if host.fast is not None else host.compiled_mount)
                if host.fast is None and host.compiled_mount:
                    core.unmount(host.compiled_mount)
            if host.fast is not None:
                host.fast.close()
            if host.passthrough is not None:
                host.passthrough.close()
            del keep[:]

    def unmount(self, point: str) -> None:  # pragma: no cover - needs a real mount
        import shutil

        tool = shutil.which("fusermount3") or shutil.which("fusermount") or shutil.which("umount")
        if tool is None:
            raise DriverError("mount_failed", "no tool to unmount found (fusermount3)")
        flag = ["-l"] if tool.endswith("umount") else ["-u", "-z"]  # lazy: a dead runtime's mount detaches too
        _run_without_the_lock([tool, *flag, point])

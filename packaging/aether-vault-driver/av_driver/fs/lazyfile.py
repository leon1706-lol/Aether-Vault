"""An upper file that takes its base version's blocks only when they are needed (rules: `rules/lazyblocks`), so changing one
byte of a large file does not copy it. `files/<id>` is sparse, `files/<id>.lazy` says which blocks it holds. The block list
is saved only after the data is on disk: after a crash it can lag behind the file, never run ahead of it."""
from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from av_driver.errors import DriverError
from av_driver.rules import lazyblocks

BLOCK = 1 << 20
LAZY_FROM = 8 << 20  # smaller files are simply copied
SUFFIX = ".lazy"
Read = Callable[[int, int], bytes]  # (offset, length) of the base version


def sidecar(data: Path) -> Path:
    return data.with_name(data.name + SUFFIX)


def _sparse(fd: int) -> None:
    """NTFS writes zeros into gaps unless the file is marked sparse; other file systems need nothing."""
    if sys.platform != "win32":  # pragma: no cover - the Windows branch below, per platform
        return
    import ctypes
    import msvcrt

    got = ctypes.c_ulong()
    ctypes.windll.kernel32.DeviceIoControl(ctypes.c_void_p(msvcrt.get_osfhandle(fd)), 0x900C4, None, 0, None, 0,
                                           ctypes.byref(got), None)  # FSCTL_SET_SPARSE; a refusal only costs disk space


def _pread(fd: int, offset: int, length: int) -> bytes:
    os.lseek(fd, offset, os.SEEK_SET)
    out = bytearray()
    while len(out) < length:
        chunk = os.read(fd, length - len(out))
        if not chunk:
            break
        out += chunk
    return bytes(out)


def _pwrite(fd: int, offset: int, data: bytes) -> None:
    os.lseek(fd, offset, os.SEEK_SET)
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


class LazyFile:
    def __init__(self, data: Path, path: str, digest: str, size: int, limit: int, block: int, present: set[int]) -> None:
        self.data, self.path, self.digest, self.size = data, path, digest, size
        self.limit, self.block, self.present = limit, block, present
        self.lock = threading.RLock()

    @classmethod
    def create(cls, data: Path, path: str, digest: str, size: int, block: int = BLOCK) -> LazyFile:
        made = cls(data, path, digest, size, size, block, set())
        fd = os.open(data, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            _sparse(fd)
            os.ftruncate(fd, size)
            os.fsync(fd)
        finally:
            os.close(fd)
        made.save()
        return made

    @classmethod
    def load(cls, data: Path) -> LazyFile | None:
        try:
            found = json.loads(sidecar(data).read_bytes().decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise DriverError("integrity_failed", f"the block list of {data.name} cannot be read") from exc
        block = int(found["block"])
        held = int(found["have"] or "0", 16)
        present = {i for i in range(held.bit_length()) if held >> i & 1}
        limit = lazyblocks.shortened(int(found["limit"]), data.stat().st_size)
        return cls(data, str(found["path"]), str(found["hash"]), int(found["size"]), limit, block, present)

    def save(self) -> None:
        held = 0
        for b in self.present:
            held |= 1 << b
        record = {"version": 1, "path": self.path, "hash": self.digest, "size": self.size, "limit": self.limit,
                  "block": self.block, "have": format(held, "x")}
        partial = self.data.with_name(self.data.name + SUFFIX + ".partial")
        with open(partial, "wb") as out:
            out.write(json.dumps(record).encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(partial, sidecar(self.data))

    def read(self, fd: int, offset: int, length: int, base: Read) -> bytes:
        with self.lock:
            length = max(0, min(length, os.fstat(fd).st_size - offset))
            out = bytearray()
            for from_base, start, count in lazyblocks.segments(offset, length, self.block, self.limit, self.present):
                out += base(start, count) if from_base else _pread(fd, start, count)
            return bytes(out)

    def write(self, fd: int, offset: int, data: bytes, base: Read) -> int:
        with self.lock:
            self._fill(fd, lazyblocks.to_fill(offset, len(data), self.block, self.limit, self.present), base)
            _pwrite(fd, offset, data)
            self.present.update(lazyblocks.touched(offset, len(data), self.block))
            return len(data)

    def truncate(self, fd: int, size: int) -> None:
        with self.lock:
            os.ftruncate(fd, size)
            os.fsync(fd)
            self.limit = lazyblocks.shortened(self.limit, size)
            self.save()

    def sync(self, fd: int) -> None:
        """Data first, then the block list."""
        with self.lock:
            os.fsync(fd)
            self.save()

    def complete(self, base: Read) -> None:
        """Takes every block still missing and becomes an ordinary file; its modification time stays."""
        with self.lock:
            before = self.data.stat()
            fd = os.open(self.data, os.O_RDWR | getattr(os, "O_BINARY", 0))
            try:
                for b in range((self.limit + self.block - 1) // self.block):
                    if b not in self.present:
                        self._fill(fd, [b], base)
                        self.present.add(b)
                os.fsync(fd)
            finally:
                os.close(fd)
            sidecar(self.data).unlink(missing_ok=True)
            os.utime(self.data, ns=(before.st_atime_ns, before.st_mtime_ns))

    def _fill(self, fd: int, blocks: list[int], base: Read) -> None:
        for b in blocks:
            start = b * self.block
            count = min(self.block, self.limit - start)
            data = base(start, count)
            if len(data) != count:
                raise DriverError("integrity_failed", f"the base of {self.path} is shorter than recorded")
            _pwrite(fd, start, data)

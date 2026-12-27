"""Linux FUSE passthrough: the kernel reads a whole, verified cache file itself and the Driver is not asked again. Needs
`CAP_SYS_ADMIN` (containers, the CSI plugin), kernel 6.9 and libfuse 3.17; without them, or with the cache on a stacked
filesystem such as overlayfs, files are read the ordinary way.

A file handed over stays readable until it is closed, like any open file. The receipt lists it as handed out in full."""
from __future__ import annotations

import ctypes
import logging
import os
import struct
import threading
from typing import Any

from av_driver.errors import DriverError
from av_driver.rules import fastpath

OPEN, CLOSE = 0x4010E501, 0x4004E502  # FUSE_DEV_IOC_BACKING_OPEN and _CLOSE
logger = logging.getLogger("av_driver")


def ioctl_backing(device: int, request: int, argument: bytes) -> int:  # pragma: no cover - needs the privilege; the live test
    libc = ctypes.CDLL(None, use_errno=True)
    result = int(libc.ioctl(device, ctypes.c_ulong(request), ctypes.create_string_buffer(argument, len(argument))))
    if result < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return result


class Passthrough:
    """One mount's handed-over files. Every open of one file goes the same way (`rules/fastpath.way`): the kernel answers
    mixed ways with an input/output error."""

    def __init__(self, host: Any, ioctl: Any = ioctl_backing) -> None:
        self.host, self._ioctl = host, ioctl
        self.device: int | None = None  # the mount's /dev/fuse, known once the kernel accepted passthrough
        self._lock = threading.Lock()
        self._handed: dict[int, tuple[int, Any, str]] = {}  # inode -> (backing id, lease, digest)
        self._handles: dict[int, tuple[int, bool]] = {}  # handle -> (inode, handed over)
        self._counts: dict[tuple[int, bool], int] = {}

    def opened(self, handle: int) -> int:
        """The kernel's number for the file to read instead of asking the Driver, or 0 for the ordinary way."""
        ino = self.host.fast_inode(handle)
        if ino is None or self.device is None:
            return 0
        entry = self.host.fast_entry(handle)
        cache, scope = self.host.service.cache, self.host.service.scope
        with self._lock:
            held = self._handed.get(ino)
            lease = None
            one = entry is not None and len(entry.pieces) == 1 and entry.size > 0
            if held is None and one and not self._counts.get((ino, False)):
                lease = cache.open(scope, entry.pieces[0].digest)  # None: not cached yet, or not to be read
            allowed = cache.may_read(scope, held[2]) if held is not None else lease is not None
            way = fastpath.way(True, entry is not None, allowed, one, lease is not None,
                               self._counts.get((ino, True), 0), self._counts.get((ino, False), 0))
            if way == "new":
                backing = self._hand_over(lease)
                if backing:
                    self._handed[ino] = (backing, lease, entry.pieces[0].digest)
                else:
                    way = "plain"
            if way != "new" and lease is not None:
                lease.close()
            if way == "refuse":
                raise DriverError("access_denied", "this file may not be read any more")
            over = way != "plain"
            self._handles[handle] = (ino, over)
            self._counts[ino, over] = self._counts.get((ino, over), 0) + 1
            number = self._handed[ino][0] if over else 0
        if over:
            self.host.handed_over(handle)
        return number

    def _hand_over(self, lease: Any) -> int:
        try:
            with open(lease.path, "rb") as file:
                return int(self._ioctl(self.device, OPEN, struct.pack("iIQ", file.fileno(), 0, 0)))
        except OSError as error:  # no privilege, or a stacked filesystem under the cache: the same for every file
            logger.info("passthrough is not possible here (%s); files are read the ordinary way", error)
            self.device = None
            return 0

    def closed(self, handle: int) -> None:
        with self._lock:
            found = self._handles.pop(handle, None)
            if found is None:
                return
            self._counts[found] -= 1
            if self._counts[found]:
                return
            del self._counts[found]
            ino, over = found
            if over:
                self._release(*self._handed.pop(ino)[:2])

    def _release(self, backing: int, lease: Any) -> None:
        if self.device is not None:
            try:
                self._ioctl(self.device, CLOSE, struct.pack("I", backing))
            except OSError:  # the mount is gone, and its backing files with it
                pass
        lease.close()

    def close(self) -> None:
        with self._lock:
            handed, self._handed = list(self._handed.values()), {}
            self._handles.clear()
            self._counts.clear()
        for backing, lease, _digest in handed:
            self._release(backing, lease)

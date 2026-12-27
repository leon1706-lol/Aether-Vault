"""The kernel path (`--adapter kernel`, Linux, needs the module and the right to mount): every file is fetched, verified
and protected first; then the kernel serves the folder and the runtime is not asked again. Read-only, complete versions
only."""
from __future__ import annotations

import os
import sys
import threading
import uuid
from collections.abc import Callable
from typing import Any

from av_driver import kernel
from av_driver.cache.hot import HotCopies
from av_driver.errors import DriverError
from av_driver.rules import kernelpath


class KernelAdapter:
    name = "kernel"
    naming = "posix"
    writable = False
    limits = ("every file is downloaded before the folder appears",)

    def __init__(self) -> None:
        self._stops: dict[str, threading.Event] = {}

    def available(self) -> bool:
        return sys.platform.startswith("linux") and kernel.loaded()

    def serve(self, host: Any, point: str, ready: Callable[[], None]) -> None:
        stop = self._stops[point] = threading.Event()
        pin = f"kernel-{uuid.uuid4().hex[:12]}"
        cache = None
        try:
            copies = self._copies(host, pin)
            cache = host.service.cache
            kernel.mount(point, shared=bool(getattr(host, "shared", False)))
            try:
                folder = os.open(point, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    for path, copy, size in copies:
                        kernel.add(folder, path, copy, size, host.tree.timestamp, verity=kernel.seal_file(copy))
                    kernel.seal(folder)
                finally:
                    os.close(folder)
            except BaseException:
                kernel.unmount(point)
                raise
            ready()
            stop.wait()
        finally:
            self._stops.pop(point, None)
            if cache is not None:
                cache.unpin(pin)

    def _copies(self, host: Any, pin: str) -> list[tuple[str, str, int]]:
        """(path, local copy, size) of every file of the version: whole, hashed, pinned."""
        service = getattr(host, "service", None)
        snapshot = getattr(host, "snapshot", None)
        if service is None or snapshot is None or not snapshot.commit or getattr(host, "writable", False):
            raise DriverError("mount_failed", "the kernel path serves one complete version of a repository, read-only")
        hot = HotCopies(service.cache, service.scope)
        empty = service.cache.root / "hot" / "empty"
        found: list[tuple[str, str, int]] = []
        for path, entry in sorted(snapshot.files.items()):
            if not kernelpath.path_accepted(path.split("/")):
                raise DriverError("mount_failed", f"the kernel path cannot show the name {path!r}")
            complete = True
            for piece in entry.pieces:
                service.cache.pin(pin, piece.digest)
                with service.get(piece.digest, piece.size):
                    pass
            if not entry.size:
                empty.touch()
                copy = empty
            elif len(entry.pieces) == 1:
                with service.get(entry.pieces[0].digest, entry.pieces[0].size) as lease:
                    copy = lease.path
            else:
                built = hot.build(entry.hash, [(p.digest, p.size) for p in entry.pieces], needed=True)
                if built is None:
                    complete, copy = False, empty
                else:
                    copy = built
            if not kernelpath.offer(complete, True, True, False):
                raise DriverError("mount_failed", f"no room in the cache for a whole copy of {path} (--cache-limit)")
            found.append((path, str(copy), entry.size))
        return found

    def unmount(self, point: str) -> None:
        try:
            kernel.unmount(point)
        finally:
            stop = self._stops.get(point)
            if stop is not None:
                stop.set()

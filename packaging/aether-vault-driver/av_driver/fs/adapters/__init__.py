"""Filesystem adapters: each only translates the OS's callbacks into `MountHost` calls and `DriverError` reasons into its errors."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Protocol

from av_driver.fs.host import MountHost


class Adapter(Protocol):
    name: str

    def available(self) -> bool: ...

    def serve(self, host: MountHost, point: str, ready: Callable[[], None]) -> None:
        """Mounts `host` at `point`, calls `ready` once the mount is usable, and blocks until it is unmounted."""

    def unmount(self, point: str) -> None: ...


def default_adapter(name: str | None = None) -> Adapter | None:
    """The adapter for this platform (or the one asked for by name), or None when no filesystem driver is usable.
    `AV_DRIVER_ADAPTER` asks for one when the caller does not."""
    name = name or os.environ.get("AV_DRIVER_ADAPTER", "").lower() or None
    name = None if name == "auto" else name
    if sys.platform.startswith("linux") and name == "kernel":  # only on request: it downloads everything first
        from av_driver.fs.adapters.kernel import KernelAdapter

        direct: Adapter = KernelAdapter()
        return direct if direct.available() else None
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        from av_driver.fs.adapters.linux import FuseAdapter

        if sys.platform == "darwin":
            from av_driver.fs.adapters.macos import MacFuseAdapter

            mac: Adapter = MacFuseAdapter()
            return mac if (name in (None, mac.name)) and mac.available() else None
        adapter: Adapter = FuseAdapter()
        return adapter if (name in (None, adapter.name)) and adapter.available() else None
    if sys.platform == "win32" and name == "projfs":  # only on request: ProjFS has limits Dokany does not have
        from av_driver.fs.adapters.projfs import ProjfsAdapter

        projected: Adapter = ProjfsAdapter()
        return projected if projected.available() else None
    if sys.platform == "win32":
        from av_driver.fs.adapters.windows import DokanAdapter

        win: Adapter = DokanAdapter()
        return win if (name in (None, win.name)) and win.available() else None
    return None

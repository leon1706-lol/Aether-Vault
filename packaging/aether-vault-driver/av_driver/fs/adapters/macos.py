"""macOS: macFUSE or FUSE-T, whichever is installed (`mfusepy` finds the library at run time; `FUSE_LIBRARY_PATH`
overrides it). Serving is the same as on Linux; finding the driver and unmounting differ. Apple is phasing out kernel
extensions, so there is no kernel part here."""
from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from av_driver.errors import DriverError
from av_driver.fs.adapters.linux import FuseAdapter

LIBRARIES = ("/usr/local/lib/libfuse-t.dylib", "/usr/local/lib/libfuse.2.dylib", "/usr/local/lib/libfuse3.dylib",
             "/opt/homebrew/lib/libfuse-t.dylib")


class MacFuseAdapter(FuseAdapter):
    naming = "macos"

    def available(self, libraries: tuple[str, ...] = LIBRARIES) -> bool:
        import importlib.util

        if importlib.util.find_spec("mfusepy") is None:
            return False
        named = os.environ.get("FUSE_LIBRARY_PATH")
        return Path(named).exists() if named else any(Path(path).exists() for path in libraries)

    def unmount(self, point: str, run: Callable[..., Any] = subprocess.run) -> None:
        if run(["umount", point], check=False, capture_output=True).returncode == 0:
            return
        done = run(["diskutil", "unmount", "force", point], check=False, capture_output=True)  # open files or a dead runtime
        if done.returncode != 0:
            raise DriverError("mount_failed", f"cannot unmount {point}: close the programs that use it and try again")

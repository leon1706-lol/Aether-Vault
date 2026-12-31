"""Small durable-file helpers. The Driver owns its folder and never writes to a repository's `.av`."""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from av_driver.errors import DriverError


def driver_home() -> Path:
    """`AV_DRIVER_HOME`, else `~/.aether-vault/driver`. Tests always set the variable."""
    override = os.environ.get("AV_DRIVER_HOME")
    return Path(override) if override else Path.home() / ".aether-vault" / "driver"


def make_private(folder: Path) -> None:
    """Creates the folder for its owner alone. Cached objects, overlays, logs and records lie below, and a home folder is
    often readable by other users of a Linux machine. On Windows the user profile is closed to them already."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        with contextlib.suppress(OSError):  # somebody else's folder (a shared location): its owner decides
            os.chmod(folder, 0o700)


def replace_retrying(source: str, target: Path, attempts: int = 100) -> None:
    """Windows refuses to replace a file another program has open at that moment (a reader, a virus scanner)."""
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.01)


def unlink_retrying(path: Path, attempts: int = 100) -> None:
    """Windows refuses to delete an open file too. One that is already gone is fine."""
    for attempt in range(attempts):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.01)


def atomic_write_json(path: Path, data: Any) -> None:
    """Write beside the target, flush to disk, then rename over it: a crash leaves the old file or the new one."""
    home = driver_home()
    if home == path.parent or home in path.parent.parents:
        make_private(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(json.dumps(data, indent=2, sort_keys=True).encode("utf-8") + b"\n")
            out.flush()
            os.fsync(out.fileno())
        replace_retrying(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_versioned(path: Path, supported: int, default: dict[str, Any]) -> dict[str, Any]:
    """The file's content, or `default` when it does not exist or is unreadable. A newer `version` is refused, never
    rewritten (exit 25)."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return dict(default)
    if not isinstance(data, dict):
        return dict(default)
    version = data.get("version")
    if isinstance(version, int) and version > supported:
        raise DriverError("format_unsupported", f"{path.name} was written by a newer AV Driver (version {version}); update aether-vault-driver")
    return data

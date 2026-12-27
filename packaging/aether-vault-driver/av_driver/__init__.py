"""AV Driver: open any Aether-Vault version as a folder. `Driver` and `Mount` are the object API; `av_driver.api` has the same
operations as plain functions."""
from __future__ import annotations

from pathlib import Path
from typing import Any

_PUBLIC = ("Driver", "Mount", "Overlay", "Limits", "Workload", "MountInfo", "CacheStats")


def __getattr__(name: str) -> Any:
    """The public classes are loaded on first use, so `import av_driver` stays cheap."""
    if name in _PUBLIC:
        from av_driver import public

        return getattr(public, name)
    if name == "DriverError":
        from av_driver.errors import DriverError

        return DriverError
    raise AttributeError(f"module 'av_driver' has no attribute '{name}'")


def driver_version() -> str:
    """The installed version, from package metadata, else from the `VERSION` file of a checkout."""
    try:
        from importlib.metadata import version

        return version("aether-vault-driver")
    except Exception:
        file = Path(__file__).resolve().parents[1] / "VERSION"
        return file.read_text(encoding="utf-8").strip() if file.is_file() else "0.0.0"

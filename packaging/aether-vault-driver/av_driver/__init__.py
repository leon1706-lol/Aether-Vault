"""AV Driver: open any Aether-Vault version as a folder. The public API arrives in `av_driver.api`."""
from __future__ import annotations

from pathlib import Path


def driver_version() -> str:
    """The installed version, from package metadata, else from the `VERSION` file of a checkout."""
    try:
        from importlib.metadata import version

        return version("aether-vault-driver")
    except Exception:
        file = Path(__file__).resolve().parents[1] / "VERSION"
        return file.read_text(encoding="utf-8").strip() if file.is_file() else "0.0.0"

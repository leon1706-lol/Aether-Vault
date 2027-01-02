"""Which edition is in effect, and switching between AV Lite and AV Main. Repositories are never converted."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile

from av_core.errors import AVError
from av_engine import editions, fsutil

from .. import contracts


def package_versions() -> dict:
    from importlib.metadata import PackageNotFoundError, version

    found = {}
    for name in ("aether-vault-lite", "aether-vault", "aether-vault-driver"):
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def store_setting(value: str) -> None:
    """Writes `edition` into the user config; `auto` removes it. Other keys are kept."""
    path = fsutil.USER_CONFIG_DIR / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    if value == "auto":
        config.pop(editions.CONFIG_KEY, None)
    else:
        config[editions.CONFIG_KEY] = value
    fsutil.atomic_write_json(path, config)


def install_command() -> list[str]:
    """pip for AV Main at exactly the installed version, so no code changes underneath."""
    lite = package_versions()["aether-vault-lite"]
    requirement = f"aether-vault=={lite}" if lite else "aether-vault"
    return [sys.executable, "-m", "pip", "install", requirement]


def install_main(request: contracts.Nothing, context) -> dict:
    """Installs AV Main. Whoever calls this has already asked the person."""
    pip = install_command()
    # `python -m` and `-c` import from the current directory first; a received folder may hold a `pip.py`.
    with tempfile.TemporaryDirectory() as clean:
        done = subprocess.run(pip, capture_output=True, encoding="utf-8", errors="replace", cwd=clean)
        importable = subprocess.run([sys.executable, "-c", "import av_main"], capture_output=True, cwd=clean)
    if done.returncode != 0 or importable.returncode != 0:
        raise AVError("validation", "pip could not install AV Main; still AV Lite.\n" + done.stderr.strip()[-2000:])
    import importlib

    importlib.invalidate_caches()
    editions.main_installed.cache_clear()
    return {"installed": True}


def choose(request: contracts.SetEdition, context) -> dict:
    store_setting(request.setting)
    return {"setting": request.setting}


def describe(request: contracts.Nothing, context) -> dict:
    return {**editions.describe(), "packages": package_versions(), "low_memory_hint": low_memory_hint()}


def low_memory_hint() -> str | None:
    from av_engine.perfprofile import active_profile_name
    from av_engine.sysres import total_ram_mb

    total = total_ram_mb()
    if total and total < 8 * 1024 and active_profile_name() != "lowmem":
        return "This machine has less than 8 GB of memory: `av hardware profile --set lowmem` lowers av's footprint."
    return None

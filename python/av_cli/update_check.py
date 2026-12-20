"""PyPI update checking — user-level config, distinct from the per-repo `.av/config`.

Checked from `av init`, `av update` and, when auto-update is on, a background process started at most every few
hours, so routine commands (`av add`, `av status`, ...) never wait for the network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass

import click

try:
    from packaging.version import InvalidVersion, Version
except ImportError:
    # Same stale-install scenario as ui.py's guarded imports — see that file's comment.
    raise click.ClickException(
        "Missing required dependency: packaging.\n"
        "Reinstall aether-vault to pick it up:\n"
        "  pip install --upgrade aether-vault   (if installed from PyPI)\n"
        "  pip install -e .                     (if installed from source)"
    )

from . import __version__, editions
from .fsutil import USER_CONFIG_DIR, atomic_write_json


def package_name() -> str:
    """The distribution this install came from, so an update never turns AV Lite into AV Main."""
    return "aether-vault" if editions.main_installed() else "aether-vault-lite"


def pypi_json_url() -> str:
    return f"https://pypi.org/pypi/{package_name()}/json"


# USER_CONFIG_DIR re-exported from fsutil (its real home now) so any existing
# `from .update_check import USER_CONFIG_DIR` caller keeps working unchanged.
USER_CONFIG_PATH = USER_CONFIG_DIR / "config.json"

_DEFAULT_USER_CONFIG = {
    "auto_update": False,
    "update_check_enabled": True,
    "last_check_ts": 0.0,
    "last_check_result": None,
}


@dataclass
class UpdateCheckResult:
    current: str
    latest: str
    is_outdated: bool


def load_user_config() -> dict:
    if USER_CONFIG_PATH.exists():
        try:
            with open(USER_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            merged = dict(_DEFAULT_USER_CONFIG)
            merged.update(cfg)
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return dict(_DEFAULT_USER_CONFIG)


def save_user_config(cfg: dict) -> None:
    atomic_write_json(USER_CONFIG_PATH, cfg)


def _fetch_latest_version(timeout: float = 2.0) -> str | None:
    # V1.5.0 perf fix: `requests` (and its urllib3/idna/charset_normalizer chain) used to sit
    # at this module's top, so merely importing `update_check` -- which `run()`'s finally
    # block does on EVERY command, even a cache-hit no-op auto-update check -- paid for it
    # unconditionally. Imported here instead, only reached when an actual HTTP call is made.
    import requests

    try:
        resp = requests.get(pypi_json_url(), timeout=timeout)
        resp.raise_for_status()
        return resp.json()["info"]["version"]
    except (requests.RequestException, KeyError, ValueError):
        return None


def _is_outdated(current: str, latest: str) -> bool:
    try:
        return Version(current) < Version(latest)
    except InvalidVersion:
        return current != latest


def _no_update_check_env() -> bool:
    """`AV_NO_UPDATE_CHECK=1` -- lets a benchmark/test time `av init` without a PyPI round
    trip skewing the number (Git/DVC's own `init` never touches the network either)."""
    return os.environ.get("AV_NO_UPDATE_CHECK", "").strip().lower() in ("1", "true", "yes")


def check_for_update(force: bool = False, cache_hours: float = 12.0) -> UpdateCheckResult | None:
    if not force and _no_update_check_env():
        return None

    cfg = load_user_config()

    if not force and not cfg.get("update_check_enabled", True):
        return None

    now = time.time()
    last_check_ts = cfg.get("last_check_ts", 0.0)
    cached = cfg.get("last_check_result")
    if not force and cached and (now - last_check_ts) < cache_hours * 3600:
        return UpdateCheckResult(
            current=cached["checked_version"],
            latest=cached["latest_version"],
            is_outdated=_is_outdated(cached["checked_version"], cached["latest_version"]),
        )

    latest = _fetch_latest_version()
    if latest is None:
        # Network failure: don't poison the cache, so the next call retries instead of
        # waiting out the cache window on a stale failure.
        return None

    cfg["last_check_ts"] = now
    cfg["last_check_result"] = {"checked_version": __version__, "latest_version": latest}
    save_user_config(cfg)

    return UpdateCheckResult(
        current=__version__, latest=latest, is_outdated=_is_outdated(__version__, latest)
    )


def list_versions() -> list[str] | None:
    """Every published version, newest first. Returns None on network failure."""
    import requests

    try:
        resp = requests.get(pypi_json_url(), timeout=5.0)
        resp.raise_for_status()
        releases = resp.json()["releases"]
    except (requests.RequestException, KeyError, ValueError):
        return None

    # An empty file list means the release was yanked/removed from PyPI.
    versions = [v for v, files in releases.items() if files]
    try:
        versions.sort(key=Version, reverse=True)
    except InvalidVersion:
        versions.sort(reverse=True)
    return versions


def maybe_auto_update() -> bool:
    """Upgrades via pip if the user has opted in and an update is available.

    Runs in the background process of `start_background_update`, never inside a command. Returns
    True only on a confirmed-successful upgrade (checked via the subprocess's return code),
    so a failed `pip install` (no network, no permissions) can't silently look like success.
    """
    import tempfile

    if _no_update_check_env():
        return False

    cfg = load_user_config()
    if not cfg.get("auto_update", False):
        return False

    result = check_for_update(force=True)
    if result is None or not result.is_outdated:
        return False

    click.secho(f"Auto-updating {package_name()} {result.current} -> {result.latest}...", fg="cyan")
    with tempfile.TemporaryDirectory() as clean:  # `python -m` would import a `pip.py` from the current directory
        proc = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", package_name()], cwd=clean)
    if proc.returncode == 0:
        click.secho(f"Updated to {result.latest}.", fg="green")
        return True

    click.secho(
        f"Auto-update to {result.latest} failed (pip exited {proc.returncode}) — "
        "run `av update` manually to see why.",
        fg="yellow",
    )
    return False


AUTO_UPDATE_EVERY_HOURS = 6.0
AUTO_UPDATE_LOG = "auto-update.log"


def start_background_update() -> bool:
    """Starts the updater on its own when auto-update is on and none ran recently. The command that asked neither
    waits for it nor shares its output, so a JSON answer stays clean."""
    cfg = load_user_config()
    if _no_update_check_env() or not cfg.get("auto_update", False):
        return False
    now = time.time()
    if now - cfg.get("auto_update_ran_ts", 0.0) < AUTO_UPDATE_EVERY_HOURS * 3600:
        return False
    cfg["auto_update_ran_ts"] = now
    save_user_config(cfg)

    # Hidden console, not DETACHED_PROCESS: pip and docker would each open a window of their own.
    detach = ({"creationflags": 0x00000200 | 0x08000000} if os.name == "nt"
              else {"start_new_session": True})
    with open(USER_CONFIG_DIR / AUTO_UPDATE_LOG, "a", encoding="utf-8") as log:
        # The user's own settings folder as cwd: `python -m` must not import a module lying in a repository.
        subprocess.Popen([sys.executable, "-m", "av_cli.update_check"], cwd=USER_CONFIG_DIR, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, **detach)
    return True


def run_auto_update() -> int:
    """The background process: first `av` itself, then a local engine that is older than the newest release."""
    maybe_auto_update()
    result = check_for_update(force=True)
    if result is not None and editions.main_installed():
        from . import docker_runtime

        click.echo(f"engine: {docker_runtime.update_running_engine(result.latest, USER_CONFIG_DIR / 'backups')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_auto_update())

"""PyPI update checking — user-level config, distinct from the per-repo `.av/config`.

Checked from `av init`, `av update` and, when auto-update is on, a background process started at most every few
hours, so routine commands (`av add`, `av status`, ...) never wait for the network.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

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

from av_engine import editions
from . import __version__
from av_engine import fsutil
from av_engine import sysres
from av_engine.fsutil import USER_CONFIG_DIR, atomic_write_json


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
    # The desktop app edits this file too; a read in the middle of its write sees half a file, and defaults saved
    # back over that would wipe the user's settings.
    for attempt in range(3):
        if not USER_CONFIG_PATH.exists():
            break
        try:
            with open(USER_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except json.JSONDecodeError:
            time.sleep(0.03 * (attempt + 1))
            continue
        except OSError:
            break
        merged = dict(_DEFAULT_USER_CONFIG)
        merged.update(cfg)
        return merged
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


@contextlib.contextmanager
def _single_flight(name: str, wait: float = 0.0) -> Iterator[bool]:
    """Yields True while this process holds the OS lock `name` in the user's settings folder, False when another
    process holds it. The lock goes with the process, so a killed holder never leaves it stuck."""
    USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(USER_CONFIG_DIR / name, "a+b") as handle:
        deadline = time.monotonic() + wait
        while not fsutil._try_os_lock(handle):
            if time.monotonic() >= deadline:
                yield False
                return
            time.sleep(0.02)
        try:
            yield True
        finally:
            fsutil._os_unlock(handle)


def _editable_install() -> bool:
    """True when `av` runs from a source checkout (`pip install -e`): an upgrade from PyPI would replace it."""
    from importlib import metadata

    for name in ("aether-vault-lite", "aether-vault"):
        try:
            raw = metadata.distribution(name).read_text("direct_url.json")
            info = json.loads(raw) if raw else {}
        except (metadata.PackageNotFoundError, ValueError):
            continue
        if isinstance(info.get("dir_info"), dict) and info["dir_info"].get("editable"):
            return True
    return False


PIP_TIMEOUT_SECONDS = 1800
DRIVER_PACKAGE = "aether-vault-driver"
_UPGRADE_PACKAGES = ("aether-vault", "aether-vault-lite", DRIVER_PACKAGE)


def _installed_version(name: str) -> str | None:
    from importlib import metadata

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _process_running(pid: int) -> bool:
    if os.name == "nt":  # pragma: no cover - the combined run is on Linux; the Windows job runs this file's tests
        import ctypes

        handle = sysres._win_open_process(pid)
        if handle is None:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        sysres._win_close_handle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - a live process of another user; a runtime is always the user's own
        return True
    return True


def _driver_mounts() -> int:
    """How many mounts the AV Driver has open, read from its own file so that nothing of the Driver is imported. A
    record a reboot or crash left behind, whose runtime is gone, does not count."""
    home = os.environ.get("AV_DRIVER_HOME")
    path = (Path(home) if home else Path.home() / ".aether-vault" / "driver") / "mounts.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    mounts = data.get("mounts") if isinstance(data, dict) else None
    if not isinstance(mounts, list):
        return 0
    owners = [record.get("runtime") if isinstance(record, dict) else None for record in mounts]
    return sum(1 for pid in owners if not isinstance(pid, int) or pid <= 0 or _process_running(pid))


def _stop_driver_runtime(directory: str) -> None:
    """Windows locks the modules a running process has loaded, so the runtime goes first."""
    try:
        subprocess.run([sys.executable, "-m", "av_cli.main", "driver", "stop"], cwd=directory, timeout=60,
                       capture_output=True, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def _pip(args: list[str], directory: str) -> int | None:
    try:
        return subprocess.run([sys.executable, "-m", "pip", "install", *args], cwd=directory, timeout=PIP_TIMEOUT_SECONDS).returncode
    except subprocess.TimeoutExpired:
        return None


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

    if _editable_install():
        click.echo("Auto-update skipped: this is an editable install of a source checkout.")
        return False

    result = check_for_update(force=True)
    if result is None or not result.is_outdated:
        return False

    before = {name: _installed_version(name) for name in _UPGRADE_PACKAGES}
    driver_there = before[DRIVER_PACKAGE] is not None
    if driver_there and _driver_mounts():
        click.echo("Auto-update skipped: AV Driver has a folder mounted. Unmount it (av fs unmount) and it updates next time.")
        return False

    names = [package_name()] + ([DRIVER_PACKAGE] if driver_there else [])
    click.secho(f"Auto-updating {' and '.join(names)} {result.current} -> {result.latest}...", fg="cyan")
    with tempfile.TemporaryDirectory() as clean:  # `python -m` would import a `pip.py` from the current directory
        if driver_there:
            _stop_driver_runtime(clean)
        code = _pip(["--upgrade", *names], clean)
        if code is None:
            click.secho(f"Auto-update to {result.latest} stopped: pip ran longer than "
                        f"{PIP_TIMEOUT_SECONDS // 60} minutes.", fg="yellow")
            return False
        if code == 0:
            click.secho(f"Updated to {result.latest}.", fg="green")
            return True
        # The packages are versioned together; a half-finished upgrade must not leave a mix behind.
        back = [f"{name}=={old}" for name, old in before.items() if old and _installed_version(name) != old]
        if back and _pip(back, clean) == 0:
            click.secho("The earlier versions were put back.", fg="yellow")

    click.secho(
        f"Auto-update to {result.latest} failed (pip exited {code}) — "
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
    # Commands that start together would all pass the time check before any of them saved it.
    with _single_flight("auto-update-claim.lock", wait=2.0) as held:
        if not held:
            return False
        cfg = load_user_config()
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
    """The background process: first `av` itself, then a local engine that is older than the newest release.
    Only one runs at a time, so two pip or docker upgrades never fight over the same install."""
    with _single_flight("auto-update.lock") as held:
        if not held:
            click.echo("Another update is already running.")
            return 0
        maybe_auto_update()
        result = check_for_update(force=True)
        if result is not None and editions.main_installed():
            from . import docker_runtime

            click.echo(f"engine: {docker_runtime.update_running_engine(result.latest, USER_CONFIG_DIR / 'backups')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_auto_update())

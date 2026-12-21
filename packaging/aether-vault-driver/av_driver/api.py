"""The public Python API of AV Driver. The CLI is a thin layer over these functions; they return plain dictionaries
with the same shape as the CLI's JSON."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

from av_driver import driver_version
from av_driver.core import config as config_mod
from av_driver.core import modules as catalogue
from av_driver.core import runtime as runtime_mod
from av_driver.core import state as state_mod
from av_driver.core.files import driver_home
from av_driver.errors import DriverError


def status() -> dict[str, Any]:
    """Installed, active, off; modules; limits in use. Starts nothing and talks to nothing."""
    state = state_mod.load()
    config = config_mod.load()
    out = state_mod.summary(state)
    out.update(version=driver_version(), home=str(driver_home()), profile=config["profile"],
               limits=config_mod.effective_limits(config), settings=config_mod.effective_settings(config),
               native=native_available(), filesystem=filesystem_drivers())
    endpoint = runtime_mod.running()
    out.update(running=endpoint is not None, pid=endpoint["pid"] if endpoint else None)
    return out


def native_available() -> bool:
    """Whether the compiled C++ part is importable. Without it, mounts say what is missing; everything else works."""
    return importlib.util.find_spec("av_driver_core") is not None


def filesystem_drivers() -> dict[str, bool]:
    """Which filesystem drivers exist on this machine (found, not loaded)."""
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return {"dokany": (system / "dokan2.dll").is_file() or (system / "dokan1.dll").is_file(),
                "projfs": (system / "ProjectedFSLib.dll").is_file()}
    if sys.platform == "darwin":
        return {"macfuse": Path("/usr/local/lib/libfuse.2.dylib").exists() or Path("/Library/Filesystems/macfuse.fs").exists(),
                "fuse-t": Path("/usr/local/lib/libfuse-t.dylib").exists() or Path("/Library/Filesystems/fuse-t.fs").exists()}
    return {"fuse3": any(Path(p).exists() for p in ("/usr/lib/libfuse3.so.3", "/usr/lib64/libfuse3.so.3",
                                                      "/lib/x86_64-linux-gnu/libfuse3.so.3", "/usr/lib/x86_64-linux-gnu/libfuse3.so.3",
                                                      "/usr/lib/aarch64-linux-gnu/libfuse3.so.3"))}


def install() -> dict[str, Any]:
    """Mark the Driver installed (inactive). Creates the folder; changes nothing else on the machine."""
    driver_home().mkdir(parents=True, exist_ok=True)
    state_mod.install()
    return status()


def uninstall(purge_cache: bool = False) -> dict[str, Any]:
    """Back to not installed. The cache stays unless `purge_cache`; the user's repositories are never touched."""
    import shutil

    runtime_mod.stop_runtime()
    state_mod.uninstall()
    home = driver_home()
    removed = []
    for name in ("config.json", "state.json", "mounts.json", "peers.json", "agents.json", "tuning.json"):
        path = home / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    if purge_cache and (home / "cache").is_dir():
        shutil.rmtree(home / "cache", ignore_errors=True)
        removed.append("cache")
    return {**status(), "removed": removed}


def enable(names: list[str] | None = None) -> dict[str, Any]:
    state_mod.enable(names)
    return status()


def disable(names: list[str] | None = None) -> dict[str, Any]:
    state_mod.disable(names)
    if not names:
        runtime_mod.stop_runtime()
    return status()


def modules() -> list[dict[str, Any]]:
    enabled = set(state_mod.load()["modules"])
    return [{"name": m.name, "title": m.title, "requires": list(m.requires), "required": m.required, "enabled": m.name in enabled}
            for m in catalogue.MODULES.values()]


def switch_off() -> dict[str, Any]:
    """Off means off: the switch is written first, so nothing can start again, then the runtime is ended."""
    state_mod.switch_off()
    runtime_mod.stop_runtime()
    return status()


def start() -> dict[str, Any]:
    """Start the runtime now (it also starts by itself when something needs it)."""
    runtime_mod.ensure_runtime()
    return status()


def stop() -> dict[str, Any]:
    """End the runtime. Nothing in the repository or the cache changes."""
    stopped = runtime_mod.stop_runtime()
    return {**status(), "was_running": stopped}


def restart() -> dict[str, Any]:
    runtime_mod.stop_runtime()
    return start()


def runtime_info() -> dict[str, Any]:
    """Ask the running runtime about itself (needs it to run)."""
    from av_driver.core import ipc

    with ipc.Client() as client:
        return dict(client.call("info"))


def logs(lines: int = 50) -> list[str]:
    path = runtime_mod.log_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-max(1, lines):]


def switch_on() -> dict[str, Any]:
    state_mod.switch_on()
    return status()


def configure(profile: str | None = None, sets: dict[str, str] | None = None) -> dict[str, Any]:
    config_mod.configure(profile=profile, sets=sets)
    return status()


def capabilities(edition: str = "lite", repository_ok: bool | None = None, remote: dict[str, Any] | None = None) -> dict[str, Any]:
    """What can be done here, by layer: the Driver itself, the edition, the repository, the remote. `remote` is the registry's
    `/api/health` `driver` block (or None for a local-only repository, or {} for a registry that does not publish one). The
    effective level is the proven minimum over the layers that apply."""
    from av_driver.rules import capability

    state = state_mod.load()
    enabled = set(state["modules"]) if state_mod.may_start(state) else set()
    found = any(filesystem_drivers().values())
    fs_level = capability.FULL if ("fs" in enabled and found and native_available()) else (capability.FALLBACK if "fs" in enabled else capability.NONE)
    repo_level = None if repository_ok is None else (capability.FULL if repository_ok else capability.NONE)

    def remote_level(key: str) -> int | None:
        if remote is None:
            return None
        return capability.FULL if remote.get(key) else capability.FALLBACK

    rows: list[tuple[str, dict[str, int | None], str]] = [
        ("mount", {"driver": fs_level, "repository": repo_level}, "needs the fs module and a filesystem driver"),
        ("range reads", {"driver": capability.FULL if "io" in enabled else capability.NONE, "remote": remote_level("range_reads")},
         "a registry without range support is read whole, piece by piece"),
        ("batch download", {"driver": capability.FULL if "io" in enabled else capability.NONE, "remote": remote_level("batch_download")},
         "without it many small pieces are fetched one by one"),
        ("verified cache", {"driver": capability.FULL if "cache" in enabled else capability.FALLBACK if enabled else capability.NONE}, "without the cache module a mount keeps verified pieces only while mounted"),
        ("workload tokens", {"driver": capability.FULL if enabled else capability.NONE, "edition": capability.FULL if edition == "main" else capability.NONE,
                             "remote": remote_level("workload_tokens")}, "Kubernetes workloads need AV Main and a registry that issues them"),
        ("gpu loading", {"driver": capability.FULL if "accel" in enabled else capability.NONE}, "needs the accel module and a supported graphics card"),
    ]
    out = []
    for name, layers, note in rows:
        present = {k: v for k, v in layers.items() if v is not None}
        if repo_level is not None and "repository" not in present and name == "mount":
            present["repository"] = repo_level
        out.append({"name": name, "layers": present, "effective": capability.effective(list(present.values())), "note": note})
    return {"driver": {"version": driver_version(), "state": state_mod.summary(state)["state"], "modules": list(state["modules"]),
                       "native": native_available(), "filesystem": filesystem_drivers()}, "capabilities": out}


def doctor() -> dict[str, Any]:
    """Named checks with the next step for each failure. `ok` is true when nothing that matters is wrong."""
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str, fix: str = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix})

    state = state_mod.load()
    installed = state["phase"] != "not_installed"
    check("installed", installed, "AV Driver is installed" if installed else "AV Driver is not enabled on this machine",
          "" if installed else "av driver install")
    try:
        config_mod.load()
        check("configuration", True, "configuration is valid")
    except DriverError as error:
        check("configuration", False, str(error), "pip install -U aether-vault-driver")
    check("native", native_available(), "the compiled part is present" if native_available() else "the compiled part is missing",
          "" if native_available() else "reinstall aether-vault-driver from a wheel for this platform")
    drivers = filesystem_drivers()
    found = [name for name, there in drivers.items() if there]
    check("filesystem driver", bool(found), f"found: {', '.join(found)}" if found else f"none of {', '.join(drivers)} is installed",
          "" if found else "av driver install --filesystem")
    check("switch", not state["off"], "switched on" if not state["off"] else "switched off", "" if not state["off"] else "av driver on")
    return {"ok": all(c["ok"] for c in checks if c["name"] in ("configuration", "switch")), "checks": checks}

"""The local registry backend (the `aether-vault-engine` Docker stack): status, start, stop and the auto-start preference.

The desktop app and `av backend` share one preference file, `~/.aether-vault/desktop.json`, so either can turn the
automatic start on or off. Everything here is quiet (no printing) so both a human command and a JSON envelope can use it.
"""
from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from av_engine.fsutil import USER_CONFIG_DIR, atomic_write_json

SETTINGS_PATH = USER_CONFIG_DIR / "desktop.json"
HEALTH_URL = "http://localhost:8000/api/health"
CONTAINERS = ("aether-vault-db", "aether-vault-redis", "aether-vault-engine")
START_TIMEOUT_SECONDS = 600
#: service name -> (container, compose service)
SERVICES = {"postgres": ("aether-vault-db", "db"), "redis": ("aether-vault-redis", "redis"),
            "engine": ("aether-vault-engine", "aether-vault-engine")}


def autostart_enabled(path: Path | None = None) -> bool:
    """On unless the file says otherwise; a missing or unreadable file means the default."""
    try:
        return bool(json.loads((path or SETTINGS_PATH).read_text(encoding="utf-8")).get("autostart_backend", True))
    except (OSError, ValueError, AttributeError):
        return True


def set_autostart(enabled: bool, path: Path | None = None) -> None:
    target = path or SETTINGS_PATH
    try:
        current = json.loads(target.read_text(encoding="utf-8"))
        current = current if isinstance(current, dict) else {}
    except (OSError, ValueError):
        current = {}
    current["autostart_backend"] = bool(enabled)
    atomic_write_json(target, current)


def healthy(url: str = HEALTH_URL, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _docker(args: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def docker_ready() -> bool:
    done = _docker(["info", "--format", "{{.ServerVersion}}"], 15)
    return bool(done and done.returncode == 0)


def status() -> dict:
    """`running` (the API answers), whether Docker is usable, and the preference."""
    return {"running": healthy(), "docker": docker_ready(), "autostart": autostart_enabled(), "url": HEALTH_URL.rsplit("/api", 1)[0]}


def start() -> dict:
    """Starts the stack when it is not already answering: existing containers are started as they are, a missing stack is
    created from the compose file. Returns `{started, already_running, message}`."""
    if healthy():
        return {"started": False, "already_running": True, "message": "backend already running"}
    if not docker_ready():
        return {"started": False, "already_running": False, "message": "Docker is not installed or not running"}
    existing = _docker(["start", *CONTAINERS], 120)
    if not (existing and existing.returncode == 0):
        from . import docker_runtime
        from . import main as _root

        compose_file, _ = docker_runtime.resolve_compose_file(_root._find_source_root())
        created = _docker(["compose", "-f", str(compose_file), "up", "-d"], START_TIMEOUT_SECONDS)
        if not (created and created.returncode == 0):
            return {"started": False, "already_running": False, "message": "could not start the containers (see `docker compose logs`)"}
    ready = _wait_healthy()
    return {"started": ready, "already_running": False, "message": "backend started" if ready else "containers started but the API did not answer in time"}


def _wait_healthy(attempts: int = 60, interval: float = 2.0) -> bool:
    import time

    for _ in range(attempts):
        if healthy():
            return True
        time.sleep(interval)
    return False


def stop() -> dict:
    """Stops the containers without removing them or their data."""
    done = _docker(["stop", *CONTAINERS], 120)
    ok = bool(done and done.returncode == 0)
    return {"stopped": ok, "message": "backend stopped" if ok else "could not stop the containers (are they running?)"}


def _wanted(service: str, action: str) -> list[str]:
    """Service names an action on `service` covers; starting the engine also starts what it needs."""
    if service == "all" or (service == "engine" and action == "start"):
        return ["postgres", "redis", "engine"]
    return [service]


def running(service: str) -> bool:
    done = _docker(["inspect", "--format", "{{.State.Running}}", SERVICES[service][0]], 30)
    return bool(done and done.returncode == 0 and done.stdout.strip() == "true")


def services() -> dict:
    return {name: {"container": container, "running": running(name)} for name, (container, _) in SERVICES.items()}


def needed_by_engine(service: str) -> bool:
    """Whether stopping this service pulls something from under a running engine."""
    return service in ("postgres", "redis") and running("engine")


def start_service(service: str) -> dict:
    """Starts one service (the engine with what it needs); a container that does not exist yet is created."""
    if not docker_ready():
        return {"ok": False, "message": "Docker is not installed or not running"}
    names = _wanted(service, "start")
    done = _docker(["start", *[SERVICES[n][0] for n in names]], 120)
    if not (done and done.returncode == 0):
        from . import docker_runtime
        from . import main as _root

        compose_file, _ = docker_runtime.resolve_compose_file(_root._find_source_root())
        done = _docker(["compose", "-f", str(compose_file), "up", "-d", *[SERVICES[n][1] for n in names]],
                       START_TIMEOUT_SECONDS)
        if not (done and done.returncode == 0):
            return {"ok": False, "message": f"could not start {service} (see `av backend logs {service}`)"}
    if service in ("engine", "all") and not _wait_healthy():
        return {"ok": False, "message": "containers started but the API did not answer in time"}
    return {"ok": True, "message": f"{service} started"}


def stop_service(service: str) -> dict:
    """Stops containers; they and their data stay."""
    names = _wanted(service, "stop")
    done = _docker(["stop", *[SERVICES[n][0] for n in names]], 120)
    ok = bool(done and done.returncode == 0)
    return {"ok": ok, "message": f"{service} stopped" if ok else f"could not stop {service} (is it running?)"}


def restart_service(service: str) -> dict:
    stopped = stop_service(service)
    if not stopped["ok"]:
        return stopped
    started = start_service(service)
    return {**started, "message": f"{service} restarted" if started["ok"] else started["message"]}


def logs(service: str, tail: int = 100) -> dict:
    """The last lines of each container's log, by service."""
    found = {}
    for name in _wanted(service, "logs"):
        done = _docker(["logs", "--tail", str(tail), SERVICES[name][0]], 60)
        if not (done and done.returncode == 0):
            return {"ok": False, "message": f"no log for {name} (does the container exist?)", "logs": found}
        found[name] = (done.stdout + done.stderr).rstrip()
    return {"ok": True, "message": "", "logs": found}

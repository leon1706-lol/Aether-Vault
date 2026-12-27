"""What the CSI node plugin does, without gRPC: publish a version at a pod's volume path, unpublish it, and put mounts back
after the plugin restarted. Each mount is a `mountproc` process of its own."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, read_versioned
from av_driver.errors import TABLE, DriverError
from av_driver.rules import guarantee, policy
from av_sdk import storage

AUDIENCE = "aether-vault"
TOKENS = "csi.storage.k8s.io/serviceAccount.tokens"
ATTRIBUTES = ("server", "project", "ref", "commit", "guarantee", "cacheLimitGb", "bandwidthMbps")
RENEW_AFTER = 600.0  # a registry credential lives at most 15 minutes
WAIT_SECONDS = 600.0  # `--guarantee complete` downloads before the volume is ready


def check_attributes(context: Mapping[str, str], extra: tuple[str, ...] = ()) -> dict[str, str]:
    """The volume's own attributes; anything unknown is refused rather than ignored."""
    own = {k: v for k, v in context.items() if not k.startswith(("csi.storage.k8s.io/", "storage.kubernetes.io/"))}
    unknown = sorted(set(own) - set(ATTRIBUTES) - set(extra))
    if unknown:
        raise DriverError("validation", f"unknown volume attribute(s): {', '.join(unknown)}. Known: {', '.join(ATTRIBUTES)}")
    missing = [k for k in ("server",) if not own.get(k)]
    if missing or not (own.get("ref") or own.get("commit")):
        raise DriverError("validation", "a volume needs the attributes `server` and `ref` or `commit`")
    if own.get("guarantee") and own["guarantee"] not in guarantee.MODES:
        raise DriverError("validation", f"guarantee must be one of {', '.join(guarantee.MODES)}")
    return own


def _number(own: Mapping[str, str], key: str) -> float | None:
    if not own.get(key):
        return None
    try:
        value = float(own[key])
    except ValueError:
        value = 0.0
    if not 0 < value < 1e9:
        raise DriverError("validation", f"{key} must be a positive number")
    return value


def service_account_token(context: Mapping[str, str], secrets: Mapping[str, str]) -> str:
    """The pod's own token (`tokenRequests`), else the `token` of the volume's publish secret."""
    try:
        token = json.loads(context.get(TOKENS) or "{}").get(AUDIENCE, {}).get("token")
    except (ValueError, AttributeError):
        token = None
    token = token or secrets.get("token")
    if not token:
        raise DriverError("auth_failed", f"no service-account token for the audience {AUDIENCE}: check the CSIDriver's tokenRequests")
    return str(token)


def exchange(server: str, token: str, project: str | None) -> dict[str, Any]:
    """A short-lived registry credential for the cluster token."""
    import requests

    try:
        storage.check_transport(server, token)
        response = requests.post(f"{server.rstrip('/')}/api/workload/token", json={"token": token, "project_id": project},
                                 timeout=30, allow_redirects=False)
    except Exception as exc:
        raise DriverError("unavailable_offline", f"the registry {server} cannot be asked: {exc}") from exc
    if response.status_code != 200:
        raise DriverError("auth_failed", "the registry refused this service account: is it bound to a project "
                                         "(`av driver workload bind`)?")
    return dict(response.json())


def _write_secret(path: Path, text: str) -> None:
    """Owner-only and replaced in one step, so a reader never sees half a credential."""
    temporary = path.with_name(path.name + ".new")
    temporary.unlink(missing_ok=True)
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    if path.exists():
        os.chmod(path, 0o600)  # Windows refuses to replace a read-only file
    os.replace(temporary, path)


def spawn(spec_file: Path) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-m", "av_driver.container.mountproc", str(spec_file)])


def detach(target: str) -> None:  # pragma: no cover - needs a real mount; covered by the kind test
    """Releases a mount point whose process is gone."""
    for command in (["fusermount3", "-uz", target], ["umount", "-l", target]):
        if shutil.which(command[0]) and subprocess.run(command, capture_output=True).returncode == 0:
            return


class Node:
    def __init__(self, root: Path, start: Callable[[Path], Any] = spawn, login: Callable[..., dict[str, Any]] = exchange,
                 release: Callable[[str], None] = detach, clock: Callable[[], float] = time.time, wait: float = WAIT_SECONDS,
                 insecure: tuple[str, ...] = ()) -> None:
        self.root, self._start, self._login, self._release, self._clock, self._wait = root, start, login, release, clock, wait
        self.root.mkdir(parents=True, exist_ok=True)
        self.insecure = insecure
        self._processes: dict[str, Any] = {}
        self._retired: dict[str, float] = {}  # counters of volumes that are gone, so that no total ever goes down
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _folder(self, volume: str) -> Path:
        return self.root / hashlib.sha256(volume.encode()).hexdigest()[:24]  # a volume id is not a safe file name

    def _lock(self, volume: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(volume, threading.Lock())

    def _alive(self, volume: str) -> bool:
        process = self._processes.get(volume)
        return process is not None and process.poll() is None

    def totals(self) -> dict[str, float]:
        """The sum over all volumes of what their mount processes last reported."""
        found = dict(self._retired)
        volumes = 0
        for path in self.root.glob("*/status.json"):
            volumes += 1
            for name, value in (read_versioned(path, 1, {}).get("totals") or {}).items():
                if name != "mounts":
                    found[name] = found.get(name, 0) + value
        found["mounts"] = volumes
        return found

    def publish(self, volume: str, target: str, context: Mapping[str, str], secrets: Mapping[str, str] | None = None) -> None:
        """Mounts the volume at `target`. Called again for a mounted volume (`requiresRepublish`) it renews the credential."""
        own = check_attributes(context)
        token = service_account_token(context, secrets or {})
        with self._lock(volume):
            folder = self._folder(volume)
            record = read_versioned(folder / "volume.json", 1, {})
            if record.get("target") == target and self._alive(volume):
                if self._clock() - float(record["renewed"]) >= RENEW_AFTER:
                    grant = self._login(own["server"], token, record["project"])
                    _write_secret(folder / "credential", grant["token"])
                    atomic_write_json(folder / "volume.json", {**record, "renewed": self._clock()})
                return
            grant = self._login(own["server"], token, own.get("project"))
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if record:  # its process is gone and may have left a dead mount behind
                self._release(str(record["target"]))
            os.makedirs(target, exist_ok=True)
            _write_secret(folder / "credential", grant["token"])
            limits = grant.get("limits") or {}
            cache = policy.limit(_bytes(_number(own, "cacheLimitGb"), 2**30), _bytes(limits.get("cache_gb"), 2**30))
            rate = policy.limit(_bytes(_number(own, "bandwidthMbps"), 125_000), _bytes(limits.get("bandwidth_mbps"), 125_000))
            spec = {"path": target, "ref": own.get("commit") or own.get("ref"), "mode": "read-only", "shared": True,
                    "guarantee": own.get("guarantee") or guarantee.COMPLETE,
                    "repo": {"kind": "remote", "url": own["server"], "project": grant["project_id"]},
                    "cache_limit": cache, "bandwidth": rate,
                    "credential_file": str(folder / "credential"), "status_file": str(folder / "status.json")}
            spec["allow_insecure"] = own["server"] in self.insecure  # decided by the plugin's administrator, never by a pod
            atomic_write_json(folder / "spec.json", {"version": 1, **spec})
            atomic_write_json(folder / "volume.json", {"version": 1, "volume": volume, "target": target,
                                                       "project": grant["project_id"], "renewed": self._clock()})
            try:
                self._mount(volume, folder)
            except DriverError as error:
                self._drop(volume, target, folder)
                if not own.get("guarantee") and "--guarantee complete needs" in str(error):
                    raise DriverError(error.reason, f"{error}. Set the volume attribute `guarantee`, for example "
                                                    "on-demand, or raise the node's cache limit.") from error
                raise

    def _mount(self, volume: str, folder: Path) -> None:
        status = folder / "status.json"
        status.unlink(missing_ok=True)
        process = self._processes[volume] = self._start(folder / "spec.json")
        end = self._clock() + self._wait
        while True:
            answer = read_versioned(status, 1, {})
            if "ok" in answer:
                if not answer.get("ok"):
                    reason = str(answer.get("reason"))
                    raise DriverError(reason if reason in TABLE else "mount_failed", str(answer.get("error")))
                return
            if process.poll() is not None:
                raise DriverError("mount_failed", "the mount process ended at once: see the node plugin's log")
            if self._clock() >= end:
                raise DriverError("mount_failed", f"the volume was not ready after {self._wait:.0f}s")
            time.sleep(0.05)

    def _drop(self, volume: str, target: str, folder: Path) -> None:
        process = self._processes.pop(volume, None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
        self._release(target)
        for name, value in (read_versioned(folder / "status.json", 1, {}).get("totals") or {}).items():
            if name.endswith("_total"):
                self._retired[name] = self._retired.get(name, 0) + value
        for name in ("credential", "credential.new"):
            if (folder / name).exists():
                os.chmod(folder / name, 0o600)
        shutil.rmtree(folder, ignore_errors=True)

    def unpublish(self, volume: str, target: str) -> None:
        """Removes the mount and what was kept for it. Calling it again is not an error."""
        with self._lock(volume):
            self._drop(volume, target, self._folder(volume))
            try:
                os.rmdir(target)
            except OSError:
                pass  # already gone, or something else lives there now

    def recover(self) -> list[str]:
        """After a restart of the plugin: mounts that have no process any more are made again with their last credential.
        Returns the volumes that are mounted again."""
        back = []
        for path in sorted(self.root.glob("*/volume.json")):
            record = read_versioned(path, 1, {})
            volume, target = str(record.get("volume")), str(record.get("target"))
            with self._lock(volume):
                if self._alive(volume):
                    continue
                self._release(target)
                try:
                    os.makedirs(target, exist_ok=True)
                    self._mount(volume, path.parent)
                except (DriverError, OSError) as error:  # its pod sees errors until kubelet publishes it again
                    print(f"av-csi: volume {volume} could not be mounted again: {error}", file=sys.stderr)
                    continue
                back.append(volume)
        return back

    def close(self) -> None:
        """Ends every mount process but keeps the records, so that `recover` can bring the volumes back."""
        for process in list(self._processes.values()):
            if process.poll() is None:
                process.terminate()
        for process in list(self._processes.values()):
            try:
                process.wait(30)
            except subprocess.TimeoutExpired:
                process.kill()
        self._processes.clear()


def _bytes(value: Any, unit: int) -> int | None:
    return None if value in (None, "") else int(float(value) * unit)

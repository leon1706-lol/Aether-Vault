"""A version inside a Docker or Podman container, by the first way that works:

`bind`    the host mounts it and the container gets the folder read-only (Linux hosts),
`helper`  a small container runs the Driver and shares its mount with the workload,
`staged`  verified copies in a named volume.

Everything made for one job carries its label, so clean-up never touches anything else. A credential reaches a container
only in `helper` mode, as an owner-readable file, never as an argument or in an image."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from av_driver.container import staged
from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import TABLE, DriverError

MODES = ("auto", "bind", "helper", "staged")
LABEL = "aether-vault.job"
HELPER_IMAGE = "aether-vault-csi"
HOST_DIR = "/var/lib/av-driver-helper"  # on the container host (inside the VM on Docker Desktop)
READY_SECONDS = 600.0

Run = Callable[..., "subprocess.CompletedProcess[str]"]


def _run(command: Sequence[str], capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(command), capture_output=capture, text=True)


def find_engine(wanted: str | None = None) -> str:
    for name in ([wanted] if wanted else ["docker", "podman"]):
        if shutil.which(name):
            return name
    raise DriverError("driver_required", f"{wanted or 'neither docker nor podman'} is not installed")


class Containers:
    def __init__(self, engine: str | None = None, run: Run = _run, platform: str = sys.platform,
                 helper_image: str = HELPER_IMAGE, manager: Callable[[], Any] | None = None) -> None:
        self.engine = engine or find_engine()
        self._runner, self.platform, self.helper_image, self._manager = run, platform, helper_image, manager
        self._mounted: dict[str, tuple[Any, str]] = {}

    def _call(self, *arguments: str, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess[str]:
        done = self._runner([self.engine, *arguments], capture=capture)
        if check and done.returncode != 0:
            raise DriverError("mount_failed", f"{self.engine} {arguments[0]} failed: {(done.stderr or '').strip()[:400]}")
        return done

    def _folder(self, job: str) -> Path:
        return driver_home() / "containers" / job

    def _run_folder(self, job: str) -> Path:
        """What a helper container is handed, its credential included: in the user's runtime folder where there is one
        (held in memory on Linux), else beside the job's record."""
        memory = os.environ.get("XDG_RUNTIME_DIR")
        return Path(memory) / "aether-vault" / "containers" / job if memory else self._folder(job) / "run"

    def _record(self, job: str, **fields: Any) -> None:
        folder = self._folder(job)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        old = read_versioned(folder / "job.json", 1, {})
        atomic_write_json(folder / "job.json", {**old, "version": 1, "job": job, "engine": self.engine, **fields})

    def _labels(self, job: str) -> list[str]:
        return ["--label", f"{LABEL}={job}"]

    # -- the three ways: each returns the source of the `-v` argument ------------------------------------------------------

    def _bind(self, job: str, repo: dict[str, Any], ref: str, options: dict[str, Any]) -> str:
        if self.platform != "linux":
            raise DriverError("mount_failed", "bind mode needs a Linux host")
        from av_driver.fs.manager import MountManager

        point = self._folder(job) / "data"
        point.mkdir(parents=True, exist_ok=True)
        manager = (self._manager or MountManager)()
        record = manager.mount({"path": str(point), "repo": repo, "ref": ref, "mode": "read-only", "shared": True, **options})
        self._mounted[job] = (manager, record["id"])
        return str(point)

    def _helper(self, job: str, repo: dict[str, Any], ref: str, options: dict[str, Any]) -> str:
        if self._call("image", "inspect", self.helper_image, check=False).returncode != 0:
            raise DriverError("driver_required", f"helper mode needs the image {self.helper_image} "
                                                 "(packaging/aether-vault-driver/Dockerfile.csi)")
        folder = self._run_folder(job)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        inside = dict(repo)
        volumes = ["-v", f"{HOST_DIR}/{job}:/mnt:rshared", "-v", f"{folder}:/run/av:ro"]
        spec: dict[str, Any] = {"path": "/mnt/data", "ref": ref, "mode": "read-only", "shared": True, "status_file": "/mnt/status.json",
                                **options}
        if repo.get("kind") == "local":
            volumes += ["-v", f"{repo['root']}:/repo:ro"]
            inside["root"] = "/repo"
        token = inside.pop("token", None)
        if token:
            secret = folder / "credential"
            handle = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(token)
            spec["credential_file"] = "/run/av/credential"
        atomic_write_json(folder / "spec.json", {"version": 1, **spec, "repo": inside})
        name = f"av-{job}-helper"
        self._record(job, helper=name, host_dir=True, image=self.helper_image)
        self._call("run", "-d", "--name", name, *self._labels(job), "--device", "/dev/fuse", "--cap-add", "SYS_ADMIN",
                   "--security-opt", "apparmor:unconfined", *volumes, "--entrypoint", "python", self.helper_image,
                   "-m", "av_driver.container.mountproc", "/run/av/spec.json")
        end = time.time() + READY_SECONDS
        while True:
            answer = self._call("exec", name, "cat", "/mnt/status.json", check=False)
            if answer.returncode == 0:
                status = json.loads(answer.stdout)
                if not status.get("ok"):
                    reason = str(status.get("reason"))
                    raise DriverError(reason if reason in TABLE else "mount_failed", str(status.get("error")))
                return f"{HOST_DIR}/{job}/data"
            running = self._call("inspect", "-f", "{{.State.Running}}", name, check=False)
            if running.returncode != 0 or running.stdout.strip() != "true" or time.time() >= end:
                logs = self._call("logs", "--tail", "20", name, check=False)
                raise DriverError("mount_failed", f"the helper container did not mount: {(logs.stderr or logs.stdout or '').strip()[:400]}")
            time.sleep(0.2)

    def _staged(self, job: str, repo: dict[str, Any], ref: str, image: str) -> str:
        volume = f"av-{job}"
        with tempfile.TemporaryDirectory(prefix="av-staged-") as temporary:
            out = Path(temporary) / "data"
            staged.export(repo, ref, out)
            self._record(job, volume=volume)
            self._call("volume", "create", *self._labels(job), volume)
            made = self._call("create", *self._labels(job), "-v", f"{volume}:/staged", image, "true").stdout.strip()
            try:
                self._call("cp", f"{out}{os.sep}.", f"{made}:/staged")
            finally:
                self._call("rm", "-f", made, check=False)
            for path in out.rglob("*"):
                if path.is_file():
                    os.chmod(path, 0o600)  # Windows cannot delete a read-only file
        return volume

    def prepare(self, repo: dict[str, Any], ref: str, image: str, mode: str = "auto",
                options: dict[str, Any] | None = None, owner: int | None = None) -> dict[str, Any]:
        """Makes the version ready for a container. Returns {"job", "mode", "source", "tried"}."""
        if mode not in MODES:
            raise DriverError("validation", f"the mode is one of {', '.join(MODES)}")
        if mode == "auto":
            # a helper would need the user's registry token inside a container; the other two ways keep it on the host
            ways = ["bind"] if self.platform == "linux" else []
            ways += ["helper"] if repo.get("kind") == "local" else []
            ways.append("staged")
        else:
            ways = [mode]
        job = uuid.uuid4().hex[:12]
        self._record(job, owner=owner)
        tried: list[str] = []
        for way in ways:
            try:
                if way == "bind":
                    source = self._bind(job, repo, ref, options or {})
                elif way == "helper":
                    source = self._helper(job, repo, ref, options or {})
                else:
                    source = self._staged(job, repo, ref, image)
            except DriverError as error:
                tried.append(f"{way}: {error}")
                if way == ways[-1] or error.reason in ("access_denied", "auth_failed", "integrity_failed"):
                    self.remove(job)
                    raise
                self._remove_parts(job)
                continue
            self._record(job, mode=way, source=source)
            return {"job": job, "mode": way, "source": source, "tried": tried}
        raise AssertionError("unreachable")  # pragma: no cover - the last way raises

    def run(self, repo: dict[str, Any], ref: str, image: str, at: str, command: Sequence[str], mode: str = "auto",
            options: dict[str, Any] | None = None, engine_args: Sequence[str] = ()) -> int:
        """Runs `command` in `image` with the version at `at`; everything made for it is removed afterwards."""
        if not at.startswith("/") or ":" in at or at == "/":
            raise DriverError("validation", "--at is an absolute folder inside the container, such as /data")
        ready = self.prepare(repo, ref, image, mode, options, owner=os.getpid())
        job = ready["job"]
        try:
            done = self._call("run", "--rm", "--name", f"av-{job}-work", *self._labels(job), *engine_args,
                              "-v", f"{ready['source']}:{at}:ro", image, *command, check=False, capture=False)
            return done.returncode
        finally:
            self.remove(job)

    def _remove_parts(self, job: str) -> None:
        record = read_versioned(self._folder(job) / "job.json", 1, {})
        mounted = self._mounted.pop(job, None)
        if mounted is not None:
            mounted[0].unmount(mounted[1])
        helper = record.get("helper")
        if helper:
            self._call("stop", "-t", "30", helper, check=False)  # SIGTERM: the helper unmounts
        for found in self._call("ps", "-aq", "--filter", f"label={LABEL}={job}", check=False).stdout.split():
            self._call("rm", "-f", found, check=False)
        if record.get("volume"):
            self._call("volume", "rm", "-f", record["volume"], check=False)
        if record.get("host_dir"):
            self._call("run", "--rm", "-v", f"{HOST_DIR}:/h", "--entrypoint", "rm", record.get("image") or self.helper_image,
                       "-rf", f"/h/{job}", check=False)
        secret = self._run_folder(job) / "credential"
        if secret.exists():
            os.chmod(secret, 0o600)
        shutil.rmtree(self._run_folder(job), ignore_errors=True)

    def remove(self, job: str) -> None:
        self._remove_parts(job)
        shutil.rmtree(self._folder(job), ignore_errors=True)

    def jobs(self) -> list[dict[str, Any]]:
        return [read_versioned(path, 1, {}) for path in sorted((driver_home() / "containers").glob("*/job.json"))]

    def cleanup(self, alive: Callable[[int], bool], job: str | None = None, everything: bool = False) -> list[str]:
        """Removes what jobs left behind: those whose `av` process is gone, the one named, or all. Returns their ids."""
        removed = []
        for record in self.jobs():
            owner = record.get("owner")
            if record.get("job") == job or everything or (job is None and owner is not None and not alive(owner)):
                self.remove(record["job"])
                removed.append(record["job"])
        return removed

"""Containers and Kubernetes (AV Main)."""
import json
import os
import subprocess

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode, emit_json, fail

from .group import driver


@driver.group("container")
def driver_container() -> None:
    """A version inside a Docker or Podman container."""


def _containers(engine: str | None, helper_image: str | None):
    host.require_driver()
    from av_driver.container import runtime
    from av_driver.core import state as state_mod
    from av_driver.errors import DriverError

    state = state_mod.load()
    if "container" not in state["modules"] or not state_mod.may_start(state):
        host.driver_error(DriverError("module_disabled", "the container module is not enabled. Enable it with: av driver enable container"))
    return host.guard(lambda: runtime.Containers(engine, helper_image=helper_image or runtime.HELPER_IMAGE))


def _container_repo(repo: str) -> dict:
    if "://" not in repo:
        return {"kind": "local", "root": os.path.abspath(repo)}
    from ...sdk.driver import driver_repo

    return driver_repo.remote_spec(repo, None)


def _container_options(command):
    for option in reversed((
        click.option("--image", required=True, help="The image to run."),
        click.option("--repo", required=True, help="A repository folder or remote://NAME."),
        click.option("--ref", default="HEAD", show_default=True),
        click.option("--mode", type=click.Choice(["auto", "bind", "helper", "staged"]), default="auto", show_default=True),
        click.option("--engine", type=click.Choice(["docker", "podman"])),
        click.option("--helper-image", help="The image of helper mode. Default: aether-vault-csi."),
        click.option("--guarantee", type=click.Choice(["on-demand", "strict", "offline", "complete"])),
        click.option("--cache-limit", help="Cache of this job, like 2G."),
        click.option("--bandwidth", help="Download limit of this job, like 100MB/s."),
    )):
        command = option(command)
    return command


def _mount_options(**values) -> dict:
    return {k: v for k, v in values.items() if v is not None}


@driver_container.command("run", context_settings={"ignore_unknown_options": True})
@_container_options
@click.option("--at", required=True, help="Where the version appears inside the container, like /data.")
@click.option("--engine-arg", "engine_args", multiple=True, help="Passed to `docker run`, one value each.")
@click.argument("command", nargs=-1, type=click.UNPROCESSED)
def container_run(image, repo, ref, mode, engine, helper_image, guarantee, cache_limit, bandwidth, at, engine_args, command) -> None:
    """Run COMMAND in IMAGE with a version at --at; everything made for it is removed afterwards."""
    containers = _containers(engine, helper_image)
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    code = host.guard(lambda: containers.run(_container_repo(repo), ref, image, at, list(command), mode, options, engine_args))
    if current_output_mode() == "json":
        emit_json(None, "driver container run", data={"exit_code": code})
    raise SystemExit(code)


@driver_container.command("mount")
@_container_options
def container_mount(image, repo, ref, mode, engine, helper_image, guarantee, cache_limit, bandwidth) -> None:
    """Make a version ready for your own `docker run`; it stays until `av driver container cleanup --job ID`."""
    containers = _containers(engine, helper_image)
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    if mode in ("auto", "bind"):  # a bind mount would end with this command
        mode = "staged" if mode == "auto" else mode
    if mode == "bind":
        fail(None, "validation", "bind mode lives only as long as `av driver container run`; use helper or staged here")
    data = host.guard(lambda: containers.prepare(_container_repo(repo), ref, image, mode, options))
    host.show(data, "driver container mount", [f"Ready ({data['mode']}). Add to your run:  -v {data['source']}:/data:ro",
                                           f"Remove it with: av driver container cleanup --job {data['job']}"])


@driver_container.command("cleanup")
@click.option("--job", help="Remove this job's containers and volume.")
@click.option("--all", "everything", is_flag=True, help="Remove every job, running ones too.")
@click.option("--engine", type=click.Choice(["docker", "podman"]))
def container_cleanup(job, everything, engine) -> None:
    """Remove what jobs left behind, for example after a crash. Other containers are never touched."""
    containers = _containers(engine, None)
    from av_driver.core.runtime import pid_alive

    removed = host.guard(lambda: containers.cleanup(pid_alive, job, everything))
    host.show({"removed": removed}, "driver container cleanup", [f"Removed {len(removed)} job(s)."])


@driver.group("kubernetes")
def driver_kubernetes() -> None:
    """Versions as volumes (CSI driver; installed with the chart deploy/helm/av-csi)."""


@driver_kubernetes.command("manifest")
@click.option("--server", required=True, help="The registry as the cluster reaches it.")
@click.option("--ref", default="main", show_default=True)
@click.option("--project", help="Needed when the service account is bound to several projects.")
@click.option("--service-account", default="default", show_default=True)
@click.option("--at", default="/data", show_default=True)
@click.option("--image", default="busybox:1.36", show_default=True)
def kubernetes_manifest(server, ref, project, service_account, at, image) -> None:
    """Print a pod that reads a version."""
    attributes = {"server": server, "ref": ref, **({"project": project} if project else {})}
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "av-reader"},
           "spec": {"serviceAccountName": service_account,
                    "containers": [{"name": "main", "image": image, "command": ["sleep", "3600"],
                                    "volumeMounts": [{"name": "version", "mountPath": at, "readOnly": True,
                                                      "mountPropagation": "HostToContainer"}]}],
                    "volumes": [{"name": "version", "csi": {"driver": "csi.aether-vault.io", "readOnly": True,
                                                            "volumeAttributes": attributes}}]}}
    host.show({"manifest": pod}, "driver kubernetes manifest", [json.dumps(pod, indent=2)])


@driver_kubernetes.command("status")
@click.option("--context", help="The kubectl context. Default: the current one.")
def kubernetes_status(context) -> None:
    """Whether the CSI driver runs in the cluster."""
    command = ["kubectl", *(["--context", context] if context else []), "get", "pods", "--all-namespaces",
               "-l", "app.kubernetes.io/name=av-csi", "-o", "json"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30)
        items = json.loads(done.stdout)["items"] if done.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        done, items = None, None
    if items is None:
        fail(None, "validation", "cannot ask the cluster: " + ((done.stderr.strip()[:300] if done else "") or "is kubectl installed?"))
    pods = [{"name": p["metadata"]["name"], "namespace": p["metadata"]["namespace"], "phase": p["status"].get("phase"),
             "node": p["spec"].get("nodeName")} for p in items]
    host.show({"installed": bool(pods), "pods": pods}, "driver kubernetes status",
          [f"{p['namespace']}/{p['name']}  {p['phase']}  {p['node']}" for p in pods]
          or ["The CSI driver is not installed: helm install av-csi deploy/helm/av-csi -n av-csi --create-namespace"])

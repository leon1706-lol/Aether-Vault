"""Containers and Kubernetes (AV Main)."""
import json

import click

from av_cli import driver_frame as host
from av_cli.core import current_output_mode, emit_json

from ... import area, contracts
from .group import _run, driver


@driver.group("container")
def driver_container() -> None:
    """A version inside a Docker or Podman container."""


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
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    code = _run(area.RUN_CONTAINER, contracts.ContainerJob(image, repo, ref, mode, engine, helper_image, options, at,
                                                           command, engine_args))["exit_code"]
    if current_output_mode() == "json":
        emit_json(None, "driver container run", data={"exit_code": code})
    raise SystemExit(code)


@driver_container.command("mount")
@_container_options
def container_mount(image, repo, ref, mode, engine, helper_image, guarantee, cache_limit, bandwidth) -> None:
    """Make a version ready for your own `docker run`; it stays until `av driver container cleanup --job ID`."""
    options = _mount_options(guarantee=guarantee, cache_limit=cache_limit, bandwidth=bandwidth)
    data = _run(area.MOUNT_CONTAINER, contracts.ContainerJob(image, repo, ref, mode, engine, helper_image, options))
    host.show(data, "driver container mount", [f"Ready ({data['mode']}). Add to your run:  -v {data['source']}:/data:ro",
                                           f"Remove it with: av driver container cleanup --job {data['job']}"])


@driver_container.command("cleanup")
@click.option("--job", help="Remove this job's containers and volume.")
@click.option("--all", "everything", is_flag=True, help="Remove every job, running ones too.")
@click.option("--engine", type=click.Choice(["docker", "podman"]))
def container_cleanup(job, everything, engine) -> None:
    """Remove what jobs left behind, for example after a crash. Other containers are never touched."""
    data = _run(area.CLEAN_CONTAINERS, contracts.ContainerCleanup(job, everything, engine))
    host.show(data, "driver container cleanup", [f"Removed {len(data['removed'])} job(s)."])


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
    data = _run(area.POD_MANIFEST, contracts.PodManifest(server, ref, project, service_account, at, image))
    host.show(data, "driver kubernetes manifest", [json.dumps(data["manifest"], indent=2)])


@driver_kubernetes.command("status")
@click.option("--context", help="The kubectl context. Default: the current one.")
def kubernetes_status(context) -> None:
    """Whether the CSI driver runs in the cluster."""
    data = _run(area.CLUSTER_STATUS, contracts.ClusterContext(context))
    host.show(data, "driver kubernetes status",
          [f"{p['namespace']}/{p['name']}  {p['phase']}  {p['node']}" for p in data["pods"]]
          or ["The CSI driver is not installed: helm install av-csi deploy/helm/av-csi -n av-csi --create-namespace"])

"""A version inside a container, and versions as Kubernetes volumes."""
from __future__ import annotations

import json
import os
import subprocess

from av_core.errors import AVError

from .. import contracts
from .driver_common import api


def _engine(context, engine: str | None, helper_image: str | None):
    api(context)
    from av_driver.container import runtime
    from av_driver.core import state as state_mod
    from av_driver.errors import DriverError

    state = state_mod.load()
    if "container" not in state["modules"] or not state_mod.may_start(state):
        raise DriverError("module_disabled", "the container module is not enabled. Enable it with: av driver enable container")
    return runtime.Containers(engine, helper_image=helper_image or runtime.HELPER_IMAGE)


def _repository(repo: str) -> dict:
    if "://" not in repo:
        return {"kind": "local", "root": os.path.abspath(repo)}
    from ..sdk.driver import driver_repo

    return driver_repo.remote_spec(repo, None)


def run_container(request: contracts.ContainerJob, context) -> dict:
    containers = _engine(context, request.engine, request.helper_image)
    code = containers.run(_repository(request.repo), request.ref, request.image, request.at, list(request.command),
                          request.mode, dict(request.options), request.engine_args)
    return {"exit_code": code}


def mount_container(request: contracts.ContainerJob, context) -> dict:
    containers = _engine(context, request.engine, request.helper_image)
    mode = request.mode
    if mode in ("auto", "bind"):  # a bind mount would end with this command
        mode = "staged" if mode == "auto" else mode
    if mode == "bind":
        raise AVError("validation", "bind mode lives only as long as `av driver container run`; use helper or staged here")
    return containers.prepare(_repository(request.repo), request.ref, request.image, mode, dict(request.options))


def cleanup(request: contracts.ContainerCleanup, context) -> dict:
    containers = _engine(context, request.engine, None)
    from av_driver.core.runtime import pid_alive

    return {"removed": containers.cleanup(pid_alive, request.job, request.everything)}


def manifest(request: contracts.PodManifest, context) -> dict:
    attributes = {"server": request.server, "ref": request.ref,
                  **({"project": request.project} if request.project else {})}
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "av-reader"},
           "spec": {"serviceAccountName": request.service_account,
                    "containers": [{"name": "main", "image": request.image, "command": ["sleep", "3600"],
                                    "volumeMounts": [{"name": "version", "mountPath": request.at, "readOnly": True,
                                                      "mountPropagation": "HostToContainer"}]}],
                    "volumes": [{"name": "version", "csi": {"driver": "csi.aether-vault.io", "readOnly": True,
                                                            "volumeAttributes": attributes}}]}}
    return {"manifest": pod}


def cluster_status(request: contracts.ClusterContext, context) -> dict:
    command = ["kubectl", *(["--context", request.context] if request.context else []), "get", "pods", "--all-namespaces",
               "-l", "app.kubernetes.io/name=av-csi", "-o", "json"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30)
        items = json.loads(done.stdout)["items"] if done.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        done, items = None, None
    if items is None:
        raise AVError("validation", "cannot ask the cluster: "
                      + ((done.stderr.strip()[:300] if done else "") or "is kubectl installed?"))
    pods = [{"name": p["metadata"]["name"], "namespace": p["metadata"]["namespace"], "phase": p["status"].get("phase"),
             "node": p["spec"].get("nodeName")} for p in items]
    return {"installed": bool(pods), "pods": pods}

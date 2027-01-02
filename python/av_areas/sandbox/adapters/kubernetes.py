"""KubernetesDriver — real `kubectl` isolation, asynchronous (v1.3.1). Same protocol as
`docker.py`, addressed by Pod name instead of a container name. `submit()` builds a
minimal Pod manifest and applies it via `kubectl apply -f -` rather than `kubectl run`
flags, since mounts and resource limits need more structure than the flag form supports.

Verified by contract tests against fixed `kubectl` output, not a live cluster.
**Isolation:** a job with `network: none` gets its own deny-all `NetworkPolicy` (ingress and egress) applied
BEFORE the pod; if that cannot be applied the job is refused, never run unisolated. With
`AV_K8S_NETWORK_POLICY=preprovisioned` the operator supplies the policy (`av-sandbox-deny-all`, selecting
the label `av-sandbox: "true"`) and the driver only checks that it exists. The cluster's CNI must enforce
NetworkPolicy (kindnet does not; Calico and Cilium do). Pods run as an unprivileged user with a read-only
root and no capabilities. Host paths are mounted only under `AV_SANDBOX_ALLOWED_ROOTS`.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from av_areas.sandbox.adapters.base import FAILED, RUNNING, SUCCEEDED, JobSpec, JobStatus
from av_areas.sandbox.service.ids import validate_job_id

_POD_PREFIX = "av-sandbox-"


def _pod_name(job_id: str) -> str:
    return f"{_POD_PREFIX}{validate_job_id(job_id)}"


_PREPROVISIONED_POLICY = "av-sandbox-deny-all"


def _policy_name(job_id: str) -> str:
    return f"{_POD_PREFIX}{validate_job_id(job_id)}-deny"


def _allowed_roots() -> list[Path]:
    raw = os.environ.get("AV_SANDBOX_ALLOWED_ROOTS", "")
    return [Path(r).resolve() for r in raw.split(os.pathsep) if r.strip()]


def mount_problem(host: str) -> str | None:
    """Why a host path may not be mounted into a pod, or None when it may."""
    try:
        resolved = Path(host).resolve()
    except (OSError, RuntimeError):
        return f"cannot resolve mount path {host!r}"
    if not any(resolved == root or root in resolved.parents for root in _allowed_roots()):
        return f"mount {host!r} is outside AV_SANDBOX_ALLOWED_ROOTS"
    return None


def _build_network_policy(spec: JobSpec) -> dict:
    return {
        "apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
        "metadata": {"name": _policy_name(spec.job_id), "labels": {"app": "av-sandbox"}},
        "spec": {"podSelector": {"matchLabels": {"av-job": _pod_name(spec.job_id)}},
                 "policyTypes": ["Ingress", "Egress"]},
    }


def _build_pod_manifest(spec: JobSpec) -> dict:
    image, *args = spec.command
    container: dict = {"name": "job", "image": image,
                       "securityContext": {"runAsNonRoot": True, "runAsUser": 65534, "runAsGroup": 65534,
                                           "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                                           "capabilities": {"drop": ["ALL"]},
                                           "seccompProfile": {"type": "RuntimeDefault"}}}
    if args:
        container["args"] = args
    resources: dict = {}
    if spec.cpu_limit or spec.memory_limit_mb:
        limits = {}
        if spec.cpu_limit:
            limits["cpu"] = str(spec.cpu_limit)
        if spec.memory_limit_mb:
            limits["memory"] = f"{spec.memory_limit_mb}Mi"
        resources["limits"] = limits
    if spec.gpu:
        resources.setdefault("limits", {})["nvidia.com/gpu"] = "1"
    if resources:
        container["resources"] = resources
    if spec.env:
        container["env"] = [{"name": k, "value": v} for k, v in spec.env.items()]

    volumes, volume_mounts = [{"name": "tmp", "emptyDir": {"sizeLimit": "512Mi"}}], [{"name": "tmp", "mountPath": "/tmp"}]
    for i, mount in enumerate(spec.mounts):
        vol_name = f"vol-{i}"
        volumes.append({"name": vol_name, "hostPath": {"path": mount.host}})
        volume_mounts.append({"name": vol_name, "mountPath": mount.container,
                              "readOnly": mount.mode == "ro"})
    if volume_mounts:
        container["volumeMounts"] = volume_mounts

    pod: dict = {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": _pod_name(spec.job_id),
                    "labels": {"app": "av-sandbox", "av-sandbox": "true", "av-job": _pod_name(spec.job_id),
                               "av-network-policy": spec.network}},
        "spec": {"containers": [container], "restartPolicy": "Never", "automountServiceAccountToken": False,
                 "securityContext": {"runAsNonRoot": True, "seccompProfile": {"type": "RuntimeDefault"}}},
    }
    pod["spec"]["volumes"] = volumes
    return pod


class KubernetesDriver:
    name = "kubernetes"
    isolation = "cluster"

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)

    def _apply(self, manifest: dict) -> str | None:
        """None on success, else why `kubectl apply` failed."""
        try:
            proc = subprocess.run(["kubectl", "apply", "-f", "-"], input=json.dumps(manifest),
                                  capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return str(exc)
        return None if proc.returncode == 0 else proc.stderr.strip()

    def _isolate(self, spec: JobSpec) -> str | None:
        """Puts the job's network isolation in place; the reason it could not be, or None."""
        if spec.network == "bridge":
            return None
        if os.environ.get("AV_K8S_NETWORK_POLICY") == "preprovisioned":
            try:
                proc = subprocess.run(["kubectl", "get", "networkpolicy", _PREPROVISIONED_POLICY],
                                      capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return str(exc)
            return None if proc.returncode == 0 else f"NetworkPolicy {_PREPROVISIONED_POLICY} not found"
        return self._apply(_build_network_policy(spec))

    def submit(self, spec: JobSpec) -> JobStatus:
        for mount in spec.mounts:
            problem = mount_problem(mount.host)
            if problem:
                return JobStatus(job_id=spec.job_id, state=FAILED, message=problem)
        why = self._isolate(spec)
        if why:
            return JobStatus(job_id=spec.job_id, state=FAILED,
                             message=f"refused: network isolation could not be set up ({why})")
        why = self._apply(_build_pod_manifest(spec))
        if why:
            self._drop_policy(spec.job_id)
            return JobStatus(job_id=spec.job_id, state=FAILED, message=f"kubectl apply failed: {why}")
        return JobStatus(job_id=spec.job_id, state=RUNNING)

    def _drop_policy(self, job_id: str) -> None:
        try:
            subprocess.run(["kubectl", "delete", "networkpolicy", _policy_name(job_id), "--ignore-not-found"],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def status(self, job_id: str) -> JobStatus:
        name = _pod_name(job_id)
        try:
            proc = subprocess.run(
                ["kubectl", "get", "pod", name, "-o",
                 "jsonpath={.status.phase} {.status.containerStatuses[0].state.terminated.exitCode}"],
                capture_output=True, text=True, timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return JobStatus(job_id=job_id, state=FAILED, message=str(exc))
        if proc.returncode != 0:
            return JobStatus(job_id=job_id, state=FAILED, message="pod not found")
        parts = proc.stdout.strip().split()
        phase = parts[0] if parts else "Unknown"
        exit_code = int(parts[1]) if len(parts) > 1 and parts[1].lstrip("-").isdigit() else None
        if phase in ("Pending", "Running"):
            return JobStatus(job_id=job_id, state=RUNNING)
        if phase == "Succeeded":
            return JobStatus(job_id=job_id, state=SUCCEEDED, exit_code=exit_code if exit_code is not None else 0)
        if phase == "Failed":
            return JobStatus(job_id=job_id, state=FAILED, exit_code=exit_code)
        return JobStatus(job_id=job_id, state=FAILED, message=f"unexpected pod phase: {phase}")

    def cancel(self, job_id: str) -> bool:
        current = self.status(job_id)
        if current.state != RUNNING:
            return False
        try:
            proc = subprocess.run(["kubectl", "delete", "pod", _pod_name(job_id), "--now"],
                                  capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return False
        self._drop_policy(job_id)
        return proc.returncode == 0

    def logs(self, job_id: str) -> str:
        try:
            proc = subprocess.run(["kubectl", "logs", _pod_name(job_id)],
                                  capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return proc.stdout + proc.stderr

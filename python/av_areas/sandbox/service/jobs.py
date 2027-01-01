"""Running a job inside a driver, asking after it, and telling the registry about it. The report is best effort: a
job runs whether or not the registry answers."""
from __future__ import annotations

import uuid
from pathlib import Path

from av_areas.agents.service import manifest
from av_core.errors import AVError
from av_core.jobs import JobSpec
from av_engine import remote
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts
from ..adapters import base
from .ids import validate_job_id


def report_job(repo_root: Path, job_id: str, driver: str, improver_id: str | None, command: list[str],
               state: str) -> None:
    """Never raises, never blocks the sandbox operation itself."""
    try:
        client = remote.registry(repo_root)
        if not client.server_available():
            return
        cfg = load_config(repo_root)
        remote.send(client, "post", "/api/sandbox/jobs", json={
            "id": job_id, "project_id": cfg["project_id"], "improver_id": improver_id,
            "driver": driver, "command": command, "state": state,
        })
    except Exception:
        pass


def report_status(repo_root: Path, job_id: str, state: str, exit_code: int | None) -> None:
    try:
        client = remote.registry(repo_root)
        if not client.server_available():
            return
        remote.send(client, "post", f"/api/sandbox/jobs/{job_id}/status",
                    json={"state": state, "exit_code": exit_code})
    except Exception:
        pass


def driver_for(name: str, repo_root: Path):
    try:
        return base.get_driver(name, repo_root)
    except ValueError as exc:
        raise AVError("validation", str(exc)) from None


def run(request: contracts.RunJob, context) -> dict:
    """The tool manifest is checked before anything runs. A job that failed is a result here; the frame decides that
    it is a failure of the call."""
    root = repository(context)
    job_id = validate_job_id(request.job_id or str(uuid.uuid4()))
    command = list(request.command)
    spec = JobSpec(job_id=job_id, command=command, cwd=root, mounts=list(request.mounts), network=request.network,
                   cpu_limit=request.cpu_limit, memory_limit_mb=request.memory_limit_mb, gpu=request.gpu,
                   timeout_secs=request.timeout_secs)
    ok, reason = manifest.verify_spec_against_manifest(spec, manifest.load_manifest(root, request.improver_id or ""))
    if not ok:
        report_job(root, job_id, request.driver, request.improver_id, command, "failed")
        raise AVError("validation", f"Tool manifest violation: {reason}")
    driver = driver_for(request.driver, root)
    isolation = getattr(driver, "isolation", "none")
    if context.extra.get("on_isolation"):
        context.extra["on_isolation"](isolation)
    status = driver.submit(spec)
    report_job(root, job_id, request.driver, request.improver_id, command, status.state)
    return {"job_id": job_id, "driver": request.driver, "isolation": isolation, "state": status.state,
            "exit_code": status.exit_code, "message": status.message}


def status(request: contracts.OneJob, context) -> dict:
    root = repository(context)
    found = driver_for(request.driver, root).status(validate_job_id(request.job_id))
    report_status(root, request.job_id, found.state, found.exit_code)
    return {"job_id": request.job_id, "state": found.state, "exit_code": found.exit_code, "message": found.message}


def cancel(request: contracts.OneJob, context) -> dict:
    root = repository(context)
    cancelled = driver_for(request.driver, root).cancel(validate_job_id(request.job_id))
    if cancelled:
        report_status(root, request.job_id, "cancelled", None)
    return {"job_id": request.job_id, "cancelled": cancelled}


def logs(request: contracts.OneJob, context) -> dict:
    root = repository(context)
    output = driver_for(request.driver, root).logs(validate_job_id(request.job_id))
    return {"job_id": request.job_id, "output": output}

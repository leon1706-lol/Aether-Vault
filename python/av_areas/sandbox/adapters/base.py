"""The one sandbox driver protocol every backend implements (v1.3.1).

**Contract every driver satisfies:**
- `submit(spec) -> JobStatus` starts the job and returns its CURRENT status -- may be
  terminal immediately (`local`, synchronous) or `"running"` for a job that continues
  after `submit()` returns (`docker`/`kubernetes`/`slurm`, which track a persistent
  handle). Callers must not assume either shape; always check `status.state`.
- `status(job_id) -> JobStatus` re-queries current state; for an already-terminal
  driver this just replays the persisted record.
- `cancel(job_id) -> bool` stops a running job; returns `False` (not an error) when
  already terminal.
- `logs(job_id) -> str` returns captured stdout+stderr, combined.

`local` is synchronous because a bare PID isn't a safe handle to re-attach to days
later; the other three track a real, addressable, persistent handle (container name,
pod, Slurm job id) their own backend provides.

Every `submit()` call is handed the resolved `JobSpec` AFTER `verify_spec_against_manifest()`
(`manifest.py`) has already checked it -- a driver only ENFORCES the mounts/network mode
it was given, never re-parses policy. What "enforced" means differs by driver capability;
see each driver's own docstring.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

# the job's data is in av_core, because tool manifests judge a job without running one
from av_core.jobs import (CANCELLED, FAILED, PENDING, RUNNING, SUCCEEDED, TERMINAL_STATES, JobSpec,  # noqa: F401
                          JobStatus, Mount)


@runtime_checkable
class SandboxDriver(Protocol):
    name: str

    def submit(self, spec: JobSpec) -> JobStatus: ...
    def status(self, job_id: str) -> JobStatus: ...
    def cancel(self, job_id: str) -> bool: ...
    def logs(self, job_id: str) -> str: ...


_DRIVERS = ("local", "docker", "kubernetes", "slurm")


def get_driver(name: str, repo_root: Path) -> SandboxDriver:
    """Resolves a driver by name -- the one place that knows the import path for each."""
    if name not in _DRIVERS:
        raise ValueError(f"Unknown sandbox driver: {name!r} (expected one of {_DRIVERS})")
    if name == "local":
        from av_areas.sandbox.adapters.local import LocalDriver
        return LocalDriver(repo_root)
    if name == "docker":
        from av_areas.sandbox.adapters.docker import DockerDriver
        return DockerDriver(repo_root)
    if name == "kubernetes":
        from av_areas.sandbox.adapters.kubernetes import KubernetesDriver
        return KubernetesDriver(repo_root)
    from av_areas.sandbox.adapters.slurm import SlurmDriver
    return SlurmDriver(repo_root)

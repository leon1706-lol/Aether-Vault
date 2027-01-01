"""What each sandbox operation takes. The job itself is `av_core.jobs.JobSpec`."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RunJob:
    command: tuple
    driver: str
    job_id: str | None = None
    improver_id: str | None = None
    mounts: tuple = ()          # of av_core.jobs.Mount
    network: str = "none"
    cpu_limit: float | None = None
    memory_limit_mb: int | None = None
    gpu: bool = False
    timeout_secs: int = 3600


@dataclass(frozen=True)
class OneJob:
    job_id: str
    driver: str


@dataclass(frozen=True)
class ReplayActions:
    target: str
    execute: bool = False
    driver: str | None = None


@dataclass(frozen=True)
class JobQueue:
    project_id: str | None = None
    state: str | None = None


@dataclass(frozen=True)
class RunQueue:
    project_id: str | None = None

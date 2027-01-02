"""What a job is: the command, what it may touch, and the state it is in."""
from __future__ import annotations

import dataclasses
from pathlib import Path

from .errors import AVError

# Job/task states — a small, closed vocabulary every driver maps onto.
PENDING = "pending"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
TERMINAL_STATES = frozenset({SUCCEEDED, FAILED, CANCELLED})


@dataclasses.dataclass
class Mount:
    host: str
    container: str
    mode: str = "ro"  # "ro" | "rw"


@dataclasses.dataclass
class JobSpec:
    """What to run and under what constraints. `job_id` is caller-assigned so the caller
    controls the addressable name, not the driver -- lets `av improver apply CS_ID` reuse
    the change-set's own id with no separate mapping table."""
    job_id: str
    command: list[str]
    cwd: Path | None = None
    env: dict[str, str] = dataclasses.field(default_factory=dict)
    mounts: list[Mount] = dataclasses.field(default_factory=list)
    network: str = "none"  # "none" | "bridge" — see each driver for what this can enforce
    cpu_limit: float | None = None       # cores
    memory_limit_mb: int | None = None
    gpu: bool = False
    timeout_secs: int = 3600


@dataclasses.dataclass
class JobStatus:
    job_id: str
    state: str
    exit_code: int | None = None
    message: str | None = None


def parse_mount(raw: str) -> Mount:
    """`host:container[:ro|rw]` as typed by a person."""
    parts = raw.split(":")
    if len(parts) not in (2, 3):
        raise AVError("validation", f'Malformed --mount {raw!r} — expected "host:container[:ro|rw]".')
    mode = parts[2] if len(parts) == 3 else "ro"
    if mode not in ("ro", "rw"):
        raise AVError("validation", f"Mount mode must be 'ro' or 'rw', got {mode!r}.")
    return Mount(host=parts[0], container=parts[1], mode=mode)

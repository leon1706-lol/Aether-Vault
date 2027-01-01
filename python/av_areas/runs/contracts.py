"""Requests of the runs area. Results are plain dictionaries: the `data` of the command's JSON envelope."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StartRun:
    name: str | None = None
    parent_run_id: str | None = None
    kind: str = "train"
    improver_id: str | None = None


@dataclass(frozen=True)
class FinishRun:
    failed: bool = False
    metrics: dict | None = None


@dataclass(frozen=True)
class ListRuns:
    project_id: str | None = None
    status: str | None = None
    kind: str | None = None
    limit: int = 20


@dataclass(frozen=True)
class OneRun:
    run_id: str


@dataclass(frozen=True)
class CheckIntegrity:
    run_id: str
    suite_id: str


@dataclass(frozen=True)
class StopRun:
    run_id: str
    reason: str | None = None


@dataclass(frozen=True)
class SetBranchPolicy:
    branch_if: str | None = None
    merge_if: str | None = None
    abandon_if: str | None = None


@dataclass(frozen=True)
class Nothing:
    """A request without options."""


@dataclass(frozen=True)
class AutoStopCheck:
    run_id: str
    metric: str
    minimize: bool = True
    patience: int = 5
    divergence_factor: float = 3.0
    stop: bool = False


@dataclass(frozen=True)
class CreateSweep:
    name: str
    spec: dict
    random_k: int | None = None
    seed: int = 0


@dataclass(frozen=True)
class RunSweep:
    sweep_id: str
    parallel: int = 1
    sandbox: bool = False
    dry_run: bool = False
    timeout: int | None = None
    only_pending: bool = True


@dataclass(frozen=True)
class OneSweep:
    sweep_id: str


@dataclass(frozen=True)
class BestTrial:
    sweep_id: str
    metric: str | None = None
    direction: str | None = None


@dataclass(frozen=True)
class CaptureRepro:
    run_id: str | None = None
    command: str | None = None
    outputs: tuple = ()


@dataclass(frozen=True)
class CheckRepro:
    run_id: str
    command: str | None = None
    rtol: float = 1e-6
    atol: float = 0.0
    metrics: str | None = None  # comma-separated
    outputs: tuple = ()
    timeout: int = 3600


@dataclass(frozen=True)
class SnapshotEnv:
    full: bool = False


@dataclass(frozen=True)
class ReplayRecipe:
    target: str | None = None
    dockerfile: bool = False
    cuda_tag: str | None = None
    validate: bool = False


@dataclass(frozen=True)
class InstallRecipe:
    """Installs pins with pip: into a venv of its own unless another place is named."""

    pins: tuple
    snapshot_id: str | None = None
    target_venv: str | None = None
    conda_env: str | None = None
    into_current: bool = False


@dataclass(frozen=True)
class CompareRuns:
    run_ids: tuple
    metrics: str | None = None  # comma-separated


@dataclass(frozen=True)
class CompareCommits:
    refs: tuple
    metrics: str | None = None


@dataclass(frozen=True)
class MakeCard:
    kind: str
    ref: str = "HEAD"
    out: str | None = None
    commit: bool = False
    inspect: bool = True
    max_inspect_mb: int = 256


@dataclass(frozen=True)
class InspectFile:
    target: str
    stats: bool = True
    units: bool = False
    match: str | None = None
    max_arrays: int = 200


@dataclass(frozen=True)
class ConvertUnits:
    value: float
    source: str
    target: str


@dataclass(frozen=True)
class CheckUnits:
    expected: tuple
    file: str | None = None
    ref: str | None = None


@dataclass(frozen=True)
class Statistics:
    hints: str | None = None  # "on" or "off" switches the upgrade tips instead

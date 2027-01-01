"""What the research operations are asked for."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IsaAtmosphere:
    altitude: float
    unit: str = "m"
    geopotential: bool = False
    delta_t: float = 0.0


@dataclass(frozen=True)
class FlowNumbers:
    """Velocity, length and the fluid, as the user wrote them: numbers or '<n> <unit>'."""

    velocity: str
    length: str
    altitude: str | None = None
    rho: str | None = None
    mu: str | None = None
    temperature: str | None = None
    mean_free_path: str | None = None
    unit_system: str = "si"


@dataclass(frozen=True)
class IndexSimulation:
    case: str
    solver: str = "auto"
    converged_below: float = 1e-5
    commit: bool = False
    tag: str | None = None


@dataclass(frozen=True)
class ValidateSurrogate:
    pred: str
    ref: str
    fields: str | None = None
    rtol: float = 1e-3
    atol: float = 0.0
    norm: str = "rel_l2"
    mask: str | None = None
    device: str | None = None
    record: bool = False
    report_path: str = "physics/validation-report.json"
    strict: bool = False


@dataclass(frozen=True)
class CheckInvariants:
    arrays_file: str
    spec_path: str
    record: bool = False
    report_path: str = "physics/check-report.json"


@dataclass(frozen=True)
class ScoreUncertainty:
    samples: str
    truth: str
    fields: str | None = None
    level: float = 0.9
    record: bool = False
    report_path: str = "physics/uq-report.json"


@dataclass(frozen=True)
class LeanProject:
    directory: str
    build: bool | None = None       # None: build when a toolchain is installed
    diff_ref: str | None = None
    timeout: int = 600


@dataclass(frozen=True)
class Equivalence:
    pairs: list
    symbols: list
    assume: str | None = None
    samples: int = 20
    timeout: float = 10.0


@dataclass(frozen=True)
class PerformanceMetrics:
    file: str
    returns_col: str | None = None
    date_col: str | None = None
    freq: str = "daily"
    rf: float = 0.0
    benchmark_col: str | None = None
    positions_col: str | None = None
    label_col: str | None = None
    signal_col: str | None = None
    record: bool = False
    report_path: str | None = None


@dataclass(frozen=True)
class LookAheadAudit:
    features: str
    labels: str
    time_col: str
    feature_time_col: str | None = None
    label_time_col: str | None = None
    label_col: str = "label"
    key_col: str | None = None
    max_corr: float = 0.9


@dataclass(frozen=True)
class CvSplit:
    times: str
    time_col: str
    label_time_col: str | None = None
    n_splits: int = 5
    purge: int = 0
    embargo: float = 0.0
    walk_forward: bool = False
    train: int | None = None
    test: int | None = None
    expanding: bool = False
    out_path: str | None = None
    commit: bool = False


@dataclass(frozen=True)
class DeflatedSharpe:
    sweep_id: str | None = None
    sharpe_key: str = "sharpe_period"
    sharpes_file: str | None = None
    sharpes_col: str = "sharpe"
    observations: int | None = None
    skew: float | None = None
    kurtosis: float | None = None
    trials: int | None = None
    var_sharpe: float | None = None
    pbo: bool = False
    returns_matrix: str | None = None
    pbo_splits: int = 16
    record: bool = False
    report_path: str | None = None


@dataclass(frozen=True)
class RecordBacktest:
    directory: str
    equity_file: str | None = None
    equity_col: str = "equity"
    trades_file: str | None = None
    config_file: str | None = None
    data_ref: str | None = None
    name: str | None = None
    freq: str = "daily"
    rf: float = 0.0


@dataclass(frozen=True)
class LinkCause:
    cause_type: str
    cause_ref: str
    effect_metric: str
    effect_delta: float | None = None
    verified: bool = False


@dataclass(frozen=True)
class ShowLinks:
    cause_ref: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class SearchRuns:
    metric: str
    direction: str = "up"
    min_delta: float = 0.0
    project_id: str | None = None

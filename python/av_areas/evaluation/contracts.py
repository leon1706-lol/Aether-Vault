"""What the evaluation operations are asked for."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Nothing:
    pass


@dataclass(frozen=True)
class InProject:
    project_id: str | None = None     # None: the repository's own project


@dataclass(frozen=True)
class RegisterSuite:
    name: str
    file: str
    blind: bool = False


@dataclass(frozen=True)
class OneSuite:
    suite_id: str


@dataclass(frozen=True)
class ScoreSuite:
    suite_id: str
    run_id: str | None = None
    score: dict | None = None


@dataclass(frozen=True)
class ListResults:
    suite_id: str | None = None
    run_id: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class OneResult:
    result_id: int


@dataclass(frozen=True)
class AddAdapter:
    name: str
    command: list


@dataclass(frozen=True)
class RunAdapter:
    name: str
    input_file: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class RegisterCanary:
    name: str
    file: str


@dataclass(frozen=True)
class RunCanary:
    name: str
    improver_id: str | None = None    # None: the locally active improver


@dataclass(frozen=True)
class CanaryStatus:
    improver_id: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class SetPolicy:
    branch: str
    metric: str | None = None
    op: str | None = None
    baseline_ref: str | None = None
    threshold: float | None = None
    require_signature: bool = False
    protect_tag: bool = False


@dataclass(frozen=True)
class OnePolicy:
    branch: str


@dataclass(frozen=True)
class DecidePromotion:
    candidate: str | None = None      # None: HEAD
    into: str = "main"
    force: bool = False


@dataclass(frozen=True)
class ReportDecision:
    decision: str
    rule: str | None = None


@dataclass(frozen=True)
class PublishPack:
    file: str
    sign: bool = True


@dataclass(frozen=True)
class OnePack:
    pack_id: str


@dataclass(frozen=True)
class PackLog:
    project_id: str | None = None
    limit: int = 20


@dataclass(frozen=True)
class SubmitReview:
    target_id: str
    decision: str
    target_type: str = "improver"
    comment: str | None = None


@dataclass(frozen=True)
class ListReviews:
    target_type: str | None = None
    target_id: str | None = None


@dataclass(frozen=True)
class SetBudget:
    scope_ref: str
    scope: str = "run"
    compute_seconds_limit: float | None = None
    storage_bytes_limit: int | None = None
    step_limit: int | None = None


@dataclass(frozen=True)
class OneBudget:
    budget_id: str


@dataclass(frozen=True)
class AttachBudget:
    budget_id: str
    run_id: str


@dataclass(frozen=True)
class SpendBudget:
    budget_id: str
    compute_seconds: float = 0
    storage_bytes: int = 0
    steps: int = 0
    auto_stop: bool = False


@dataclass(frozen=True)
class SetCompanyRules:
    require_review: bool = False
    require_canaries: bool = False
    require_signature: bool = False
    checks: tuple[str, ...] = ()
    branches: tuple[str, ...] = ()
    driver_modes: tuple[str, ...] = ()
    driver_signed_only: bool = False
    driver_audit: bool = False
    driver_cache_gb: float | None = None
    driver_bandwidth_mbps: float | None = None
    migration_file: str | None = None


@dataclass(frozen=True)
class TestCompanyRules:
    rules_file: str
    plan_file: str
    source: str = ""
    target: str = ""

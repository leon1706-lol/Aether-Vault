"""What the agents operations are asked for."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Nothing:
    pass


# -- improver versions and their gate --------------------------------------------

@dataclass(frozen=True)
class Register:
    code_paths: tuple = ()
    prompt_paths: tuple = ()
    tool_schema_paths: tuple = ()
    parent_id: str | None = None      # None: the active version, if any
    policy_pack_id: str | None = None
    sign: bool = True


@dataclass(frozen=True)
class OneImprover:
    improver_id: str


@dataclass(frozen=True)
class ListImprovers:
    project_id: str | None = None     # None: the repository's own project
    limit: int = 20


@dataclass(frozen=True)
class Lineage:
    improver_id: str
    depth: int = 50


@dataclass(frozen=True)
class Propose:
    diff_text: str
    rationale: str
    risk: str = "low"
    improver_id: str | None = None


@dataclass(frozen=True)
class ReviewChangeSet:
    change_set_id: str
    decision: str                     # "approved" or "rejected"


@dataclass(frozen=True)
class OneChangeSet:
    change_set_id: str


@dataclass(frozen=True)
class SetGate:
    branch: str
    require_canaries: bool | None = None
    require_signature: bool | None = None
    require_review: bool | None = None


@dataclass(frozen=True)
class OneGate:
    branch: str


@dataclass(frozen=True)
class Promote:
    candidate: str | None = None      # None: the active version
    into_branch: str = "main"
    force: bool = False
    dry_run: bool = False


@dataclass(frozen=True)
class Rollback:
    target_id: str | None = None      # None: the version before the last applied change set


# -- tasks and plans --------------------------------------------------------------

@dataclass(frozen=True)
class ProposeTask:
    title: str
    description: str | None = None
    difficulty: str | None = None


@dataclass(frozen=True)
class ListTasks:
    project_id: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class SetTaskStatus:
    task_id: str
    status: str                       # "accepted" or "rejected"


@dataclass(frozen=True)
class PlanFile:
    file: str


@dataclass(frozen=True)
class CreatePlan:
    document: dict


@dataclass(frozen=True)
class OnePlan:
    plan_id: str


@dataclass(frozen=True)
class AttachPlan:
    plan_id: str
    run_id: str


# -- what was learned ---------------------------------------------------------------

@dataclass(frozen=True)
class AddStrategy:
    technique: str
    outcome: str                      # "worked", "failed" or "inconclusive"
    hyperparameters: dict | None = None
    data_mix: dict | None = None
    run_ids: tuple = ()


@dataclass(frozen=True)
class SearchStrategy:
    technique: str | None = None
    outcome: str | None = None
    query: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class OneStrategy:
    entry_id: str
    project_id: str | None = None


@dataclass(frozen=True)
class UpdateLessons:
    document: dict


@dataclass(frozen=True)
class CurrentLessons:
    project_id: str | None = None


@dataclass(frozen=True)
class SearchLessons:
    query: str
    project_id: str | None = None
    limit: int = 20


@dataclass(frozen=True)
class PostClaim:
    claim: str
    evidence: tuple = ()              # of {"type": ..., "ref": ...}


@dataclass(frozen=True)
class ListClaims:
    status: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class OneClaim:
    entry_id: str


@dataclass(frozen=True)
class AddCritique:
    target_id: str
    objection: str
    target_type: str = "improver"     # "improver" or "change_set"


@dataclass(frozen=True)
class ListCritiques:
    target_type: str | None = None
    target_id: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class FinishCritique:
    critique_id: str
    action: str                       # "resolve" or "waive"
    resolution: str | None = None


# -- context memory ------------------------------------------------------------------

@dataclass(frozen=True)
class Note:
    note: str
    agent: str | None = None          # None: AV_AUTHOR


@dataclass(frozen=True)
class SearchNotes:
    query: str
    run_id: str | None = None
    since: str | None = None
    case_sensitive: bool = False


@dataclass(frozen=True)
class CompareHandoff:
    against: str | None = None        # None: the newest snapshot


@dataclass(frozen=True)
class ExportContext:
    format: str = "json"              # "avh", "md" or "json"
    out: str | None = None


# -- tool manifests and the freeze --------------------------------------------------

@dataclass(frozen=True)
class SetManifest:
    improver_id: str
    writable_paths: tuple = ()
    network: str | None = None
    network_destinations: tuple = ()
    gpu: bool | None = None
    publish: bool = False


@dataclass(frozen=True)
class VerifyManifest:
    improver_id: str
    spec: object                      # what a sandbox job asks for: its mounts, network and GPU


@dataclass(frozen=True)
class SetFreeze:
    frozen: bool
    reason: str | None = None


@dataclass(frozen=True)
class Incident:
    reason: str = "incident rollback"
    everything: bool = False
    model_to: str | None = None


@dataclass(frozen=True)
class WriteHandoff:
    update: bool = False
    note: str | None = None
    instructions_file: str | None = None
    diff_weights: bool = False
    since: str | None = None
    with_memory: bool = True


@dataclass(frozen=True)
class PublishHandoff:
    avh_path: str


@dataclass(frozen=True)
class OneSnapshot:
    snapshot_id: str

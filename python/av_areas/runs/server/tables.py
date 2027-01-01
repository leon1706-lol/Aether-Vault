"""The tables of the runs area: runs and the commits filed under them."""
from sqlalchemy import Column, DateTime, ForeignKey, Index, JSON, String, Text

from av_server.tablebase import Base, _new_uuid, utcnow_naive


class DBRun(Base):
    """A first-class Experiment/Run: groups commits produced by one training effort.

    Agents and humans alike start runs (`av run start` / SDK / POST /api/runs); every
    commit pushed while a run is active is filed into run_commits, and metrics_summary
    keeps the LATEST value per metric so lineage queries never need to walk trees.
    parent_run_id enables 'this fine-tune descended from that run' chains.
    """
    __tablename__ = "runs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=True)
    # created | running | completed | failed — plain strings keep SQLite heal-tests portable.
    status = Column(String, nullable=False, default="created")
    # v1.3.1 (RSI R1, todo.md A.1): train | meta | scoring | eval — a "meta" run improves
    # the improver (agent code/prompts/tools/policy), not the target model directly.
    # server_default="train" so migration 0006 backfills every pre-v1.3.1 row without a
    # NULL, matching what every existing run always semantically was.
    kind = Column(String, nullable=False, default="train")
    # v1.3.1: which improver version (DBImproverVersion.id) authored this run, when known.
    # No FK — same shallow/out-of-order-write rationale as parent_run_id below.
    improver_id = Column(String, nullable=True, index=True)
    # v1.3.1 (RSI R2, migration 0007): metric-gaming detection signals — train/eval gap,
    # eval-only improvement, data-overlap (exact set intersection of CAS object hashes
    # between the training tree and an eval suite's objects). Computed and attached by
    # the CLI/SDK at run-finish time; null until then.
    integrity_signals = Column(JSON, nullable=True)
    # v1.3.1 (RSI R3, migration 0008): experiment planner + budget account pointers, and
    # why an auto-stopped run stopped (plateau|divergence|nan|canary_failure|budget|None).
    plan_id = Column(String, nullable=True, index=True)
    budget_id = Column(String, nullable=True, index=True)
    stop_reason = Column(String, nullable=True)
    # v1.3.1 (RSI R4, migration 0009): which lessons-object version this run's agent
    # last read before starting — `av run start` warns (never blocks) when unset.
    lessons_id = Column(String, nullable=True, index=True)
    parent_run_id = Column("parent_run_id", String, ForeignKey("runs.id"), nullable=True)
    created_by = Column(String, nullable=True)  # resolved auth identity ('owner'/username)
    config_hash = Column(String, nullable=True)
    code_pointer = Column(JSON, nullable=True)  # {git_remote, git_sha, dirty}
    # v1.2.5: opt-in pointer to a published `.avh` context-memory object (`av handoff
    # --publish`). Null unless the repo owner explicitly published — notes can hold
    # private reasoning, so this is never set implicitly by a normal commit/push.
    avh_object_id = Column(Text, nullable=True)
    env_snapshot_id = Column(String, nullable=True)
    # v1.3.0 (todo.md item 7): the most recent av promote/merge policy decision made for
    # THIS run's active commit, reported by the CLI via POST /api/runs/{id}/policy-outcome
    # right after enforce_policy()/promote() decides — {"decision": "allow"|"deny",
    # "rule": str|None, "at": ISO-8601}. Null until the first decision for this run.
    policy_outcome = Column(JSON, nullable=True)
    # Latest value per metric name: {"val_loss": 0.31, "steps": 12000} — refreshed on
    # every linked commit push. Query-friendly without walking commit trees.
    metrics_summary = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_runs_project_status", "project_id", "status"),
        Index("ix_runs_parent", "parent_run_id"),
    )


class DBRunCommit(Base):
    """Join table: which commits belong to which run (a run usually spans many)."""
    __tablename__ = "run_commits"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    run_id = Column(String, ForeignKey("runs.id"), primary_key=True)
    commit_hash = Column(String, ForeignKey("commits.hash"), primary_key=True)
    created_at = Column(DateTime, default=utcnow_naive)

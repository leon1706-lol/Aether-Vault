"""The tables of the agents area."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, JSON, String

from av_server.tablebase import Base, _new_uuid, utcnow_naive


class DBImproverVersion(Base):
    """One version of the improver (agent code/prompts/tool schemas/policy-pack ref),
    content-addressed via `manifest_object_id`. `parent_id` (no FK — see module-level
    rationale) forms the improver lineage graph `GET /api/improvers/{id}/lineage` walks."""
    __tablename__ = "improver_versions"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    manifest_object_id = Column(String, nullable=False)
    parent_id = Column(String, nullable=True, index=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBChangeSet(Base):
    """A structured self-edit proposal (diff + rationale + predicted risk) against an
    improver version. `object_id` is the CAS id of the actual proposal document."""
    __tablename__ = "change_sets"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=True, index=True)
    object_id = Column(String, nullable=False)
    # proposed | approved | rejected | applied | rolled_back
    status = Column(String, nullable=False, default="proposed")
    risk = Column(String, nullable=True)  # low | medium | high
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)

    __table_args__ = (Index("ix_change_sets_project_status", "project_id", "status"),)


class DBTask(Base):
    """A curriculum task/difficulty-ramp proposal (todo.md B.8)."""
    __tablename__ = "tasks"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=True)
    difficulty = Column(String, nullable=True)
    status = Column(String, nullable=False, default="proposed")  # proposed|accepted|rejected
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBPlan(Base):
    """An experiment plan (hypotheses, ablations, budget, stop rules) — content-addressed
    like every other RSI artifact (todo.md D.16)."""
    __tablename__ = "plans"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBStrategyEntry(Base):
    """A searchable record of what worked/failed across lineages (todo.md E.22) — beyond
    `.avh` context-memory notes, which are per-repo and not cross-run-queryable."""
    __tablename__ = "strategy_entries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    technique = Column(String, nullable=False)
    hyperparameters = Column(JSON, nullable=True)
    data_mix = Column(JSON, nullable=True)
    outcome = Column(String, nullable=False)  # worked | failed | inconclusive
    run_ids = Column(JSON, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBLessons(Base):
    """A versioned "what we believe now" document (todo.md E.23) — content-addressed and
    append-only-by-convention (each update is a NEW row; `/latest` by `created_at`
    resolves the current version), same pattern as `policy_packs` minus the hash-chain
    (lessons revise freely; they are not a tamper-evident policy log)."""
    __tablename__ = "lessons"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBCritique(Base):
    """A structured objection attached to a change set OR an improver version (todo.md
    H.35) — must be resolved or explicitly waived before promotion clears; a waiver is
    itself audited. Same target_type/target_id generalization as `DBReview`."""
    __tablename__ = "critiques"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=False)  # "change_set" | "improver"
    target_id = Column(String, nullable=False, index=True)
    author = Column(String, nullable=True)
    objection = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")  # open | resolved | waived
    resolution = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBBlackboardEntry(Base):
    """A durable shared claim with authors and evidence links (todo.md H.36) — beyond the
    ordered event stream, a place for hypotheses that outlive any one event."""
    __tablename__ = "blackboard_entries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    claim = Column(String, nullable=False)
    author = Column(String, nullable=True)
    evidence = Column(JSON, nullable=True)  # [{"type": "run"|"commit"|"critique", "ref": str}]
    status = Column(String, nullable=False, default="open")  # open | resolved
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBProjectFreeze(Base):
    """Global per-project kill-switch state (todo.md C.15/I.40): while `frozen`, the
    server denies every write except reads and rollback — enforced both client-side
    (`_AuthRetryGroup.invoke()`) and here, so a compromised/rogue local client can't just
    skip the check."""
    __tablename__ = "project_freeze"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    project_id = Column(String, primary_key=True)
    frozen = Column(Boolean, nullable=False, default=False)
    reason = Column(String, nullable=True)
    frozen_by = Column(String, nullable=True)
    frozen_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=True, onupdate=utcnow_naive)


class DBToolManifest(Base):
    """A published version of an improver version's tool permission manifest (todo.md
    G.30) — append-only version history, `/latest` resolved by `created_at`, same pattern
    as `DBLessons`/`DBPolicyPack` minus the hash-chain."""
    __tablename__ = "tool_manifests"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

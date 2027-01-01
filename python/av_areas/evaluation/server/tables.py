"""The tables of the evaluation area."""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, String

from av_server.tablebase import Base, _new_uuid, utcnow_naive


class DBPolicyPack(Base):
    """A published, signed policy pack — append-only and hash-chained (`prev_id` +
    `chain_hash`) so the sequence of promotion-rule changes is itself tamper-evident,
    the same "tamper evidence, not a trust network" guarantee signed commits carry
    (`python/av_core/signing.py`). `object_id` is the CAS id of the actual pack document
    (see `.av/policies.json`'s `policy_version: 2` shape, `cmd_policy.py`)."""
    __tablename__ = "policy_packs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    prev_id = Column(String, nullable=True)
    chain_hash = Column(String, nullable=False)
    published_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (Index("ix_policy_packs_project_created", "project_id", "created_at"),)


class DBCanaryResult(Base):
    """One capability-canary run's outcome for a given improver version — the mandatory
    pass gate `av improver promote` checks before allowing an improver promotion."""
    __tablename__ = "canary_results"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=False, index=True)
    suite_object_id = Column(String, nullable=False)
    passed = Column(Boolean, nullable=False)
    details = Column(JSON, nullable=True)
    run_id = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBEvalSuite(Base):
    """A task/eval suite definition — content-addressed like `DBImproverVersion`. `frozen`
    (todo.md B.7): once true, no route may mutate this row's `object_id`/metadata again —
    a training run may not modify the eval it's scored against. `blind` (todo.md F.26):
    results against this suite are score-redacted for any reader without the `scorer`
    scope until explicitly revealed (`DBEvalResult.revealed`)."""
    __tablename__ = "eval_suites"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    name = Column(String, nullable=True)
    frozen = Column(Boolean, nullable=False, default=False)
    blind = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBEvalResult(Base):
    """One scoring outcome against an eval suite — `POST /api/eval/results` requires the
    `scorer` scope (todo.md F.25: the held-out eval vault's actual enforcement is this
    scope check, not a separate mechanism). `revealed` defaults True (ordinary, non-blind
    scoring); a blind suite's results are created with `revealed=False` and only flipped
    by `POST /api/eval/results/{id}/reveal` (also `scorer`-scoped)."""
    __tablename__ = "eval_results"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    suite_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=True, index=True)
    score = Column(JSON, nullable=True)
    details = Column(JSON, nullable=True)
    revealed = Column(Boolean, nullable=False, default=True)
    scored_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBEvalAdapter(Base):
    """An external eval adapter registration (todo.md F.27): `command` is a JSON argv
    list — the subprocess contract is JSON on stdin, JSON on stdout, non-zero exit =
    failed scoring (see `av eval adapter run`), so success can't be silently redefined
    in-tree by whatever's currently checked in."""
    __tablename__ = "eval_adapters"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    command = Column(JSON, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBBudget(Base):
    """A compute/storage/step quota, scoped to one run or a whole lineage (todo.md D.17).
    Counters are stored inline (not JSON) so SQL can increment/aggregate them directly —
    `av budget consume` does an atomic `UPDATE ... SET x_used = x_used + :delta`, never a
    read-modify-write race between two processes consuming the same budget concurrently."""
    __tablename__ = "budgets"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    scope = Column(String, nullable=False)  # "run" | "lineage"
    scope_ref = Column(String, nullable=False, index=True)  # a run_id, or a lineage root run_id
    compute_seconds_limit = Column(Float, nullable=True)
    storage_bytes_limit = Column(BigInteger, nullable=True)
    step_limit = Column(Integer, nullable=True)
    compute_seconds_used = Column(Float, nullable=False, default=0.0)
    storage_bytes_used = Column(BigInteger, nullable=False, default=0)
    steps_used = Column(Integer, nullable=False, default=0)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBReview(Base):
    """A reviewer's decision on a change set OR an improver version (todo.md H.34) —
    `av improver promote`'s dual gate consults reviews against the CANDIDATE improver id
    directly when `.av/improver_policy.json` sets `require_review`, since one improver
    version can be the eventual promotion target regardless of which change set (if any)
    produced it."""
    __tablename__ = "reviews"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=False)  # "change_set" | "improver"
    target_id = Column(String, nullable=False, index=True)
    reviewer = Column(String, nullable=True)
    decision = Column(String, nullable=False)  # approve | reject
    comment = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

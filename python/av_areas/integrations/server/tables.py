"""Tables of the integrations area: organisation migrations and the webhooks with their delivery ledger."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text

from av_server.tablebase import Base, _new_uuid, utcnow_naive


class DBMigrationConnection(Base):
    __tablename__ = "migration_connections"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    kind = Column(String, nullable=False)
    url = Column(String, nullable=False, default="")
    options = Column(JSON, nullable=False, default=dict)
    secret = Column(Text)  # encrypted; only the worker holding a job's lease ever reads it
    created_by = Column(String, nullable=False)


class DBMigrationBatch(Base):
    __tablename__ = "migration_batches"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    window_start = Column(Integer)
    window_end = Column(Integer)
    max_parallel = Column(Integer, nullable=False, default=2)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False)


class DBMigrationJob(Base):
    __tablename__ = "migration_jobs"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    batch_id = Column(String, ForeignKey("migration_batches.id"), nullable=False, index=True)
    source = Column(String, nullable=False)
    connection = Column(String)
    target_project = Column(String, nullable=False)
    owner = Column(String, nullable=False)
    state = Column(String, nullable=False)
    plan = Column(JSON, nullable=False, default=dict)
    plan_hash = Column(String, nullable=False)
    approved_hash = Column(String)
    requested_by = Column(String, nullable=False)
    approved_by = Column(String)
    changed_by = Column(String, nullable=True)  # who last replaced the plan
    attempts = Column(Integer, nullable=False, default=0)
    lease_worker = Column(String)
    lease_until = Column(DateTime)
    repeat_minutes = Column(Integer)
    next_run = Column(DateTime)
    progress = Column(JSON)
    report = Column(JSON)
    created_at = Column(DateTime, nullable=False)


class DBMigrationIdentity(Base):
    __tablename__ = "migration_identities"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    source = Column(String, primary_key=True)
    foreign_user = Column(String, primary_key=True)
    username = Column(String, nullable=False)
    confirmed_by = Column(String, nullable=False)


class DBMigrationEvent(Base):
    __tablename__ = "migration_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("migration_jobs.id"), nullable=False, index=True)
    ts = Column(DateTime, nullable=False)
    kind = Column(String, nullable=False)
    who = Column(String, nullable=False)
    detail = Column(JSON)


class DBMigrationCertificate(Base):
    """A Migration Integrity Certificate a worker sent with its report; `id` is the hash of what was signed."""
    __tablename__ = "migration_certificates"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True, nullable=False)
    job_id = Column(String, ForeignKey("migration_jobs.id"), nullable=False, index=True)
    project = Column(String, nullable=False)
    result = Column(String, nullable=False)
    signer = Column(String, nullable=False)
    document = Column(JSON, nullable=False)
    organisation_signature = Column(Text)
    created_at = Column(DateTime, nullable=False)


class DBWebhook(Base):
    """A subscriber URL that receives signed POSTs for matching events."""
    __tablename__ = "webhooks"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    url = Column(String, nullable=False)
    # Stored verbatim because deliveries must be SIGNED with it (HMAC-SHA256 over the
    # body); never returned by any API response (masked listing only).
    secret = Column(String, nullable=False)
    project_id = Column(String, nullable=True, index=True)  # null = all projects
    kinds = Column(JSON, nullable=True)  # null = all kinds; else list of kind strings
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow_naive)
    # v1.2.5 delivery health — updated by _deliver_one() on every attempt outcome, so
    # "is this webhook currently healthy?" doesn't require joining webhook_deliveries.
    last_success_at = Column(DateTime, nullable=True)
    last_failure_at = Column(DateTime, nullable=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    # Set (with `active` flipped false) when consecutive_failures crosses
    # AV_WEBHOOK_DISABLE_AFTER; cleared by `av webhooks enable`.
    disabled_reason = Column(Text, nullable=True)


class DBWebhookDelivery(Base):
    """Per-attempt webhook delivery ledger (v1.2.2, migration 0003).

    Every fan-out attempt is persisted BEFORE the POST goes out ('pending') and updated
    after ('delivered' / 'failed'). Failed rows carry next_retry_at and are re-driven by
    the server's retry worker until AV_WEBHOOK_MAX_ATTEMPTS is exhausted → 'dead'
    (dead-letter). The event's kind/payload/project_id are snapshotted onto the row so a
    retry reconstructs the byte-identical signed body even if the original event has since
    been retention-swept from `events`.
    """
    __tablename__ = "webhook_deliveries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    webhook_id = Column(String, ForeignKey("webhooks.id"), nullable=False, index=True)
    event_id = Column(Integer, nullable=True, index=True)
    event_kind = Column(String, nullable=True)
    project_id = Column(String, nullable=True)
    payload = Column(JSON, nullable=True)
    attempt = Column(Integer, nullable=False, default=1)
    # pending | delivered | failed | dead
    status = Column(String, nullable=False, default="pending", index=True)
    response_code = Column(Integer, nullable=True)
    last_error = Column(String, nullable=True)
    next_retry_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)

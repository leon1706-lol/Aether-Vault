"""Migration connections, batches, jobs, identities, certificates and legal holds."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text

from av_server.tablebase import Base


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


class DBLegalHold(Base):
    """One project's data may not be removed while its row has no `released_at`."""
    __tablename__ = "legal_holds"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    project_id = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    set_by = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False)
    released_at = Column(DateTime)
    released_by = Column(String)
    release_reason = Column(Text)

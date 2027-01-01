"""Events and the audit log. The run tables live with the runs area, the webhooks with the integrations area."""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String

from av_areas.runs.server.tables import DBRun, DBRunCommit  # noqa: F401 - 1.16 imports them from here

from av_server.tablebase import Base, utcnow_naive


class DBEvent(Base):
    """Append-only event stream: the resumable cursor feed agents/orchestrators poll.

    id is an autoincrementing integer — its monotonicity IS the cursor contract
    (?since=<last seen id> returns strictly newer events in id order).
    """
    __tablename__ = "events"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime, default=utcnow_naive, nullable=False)
    project_id = Column(String, nullable=True, index=True)
    kind = Column(String, nullable=False)  # commit | ref | run | promote | gc | webhook_test
    payload = Column(JSON, nullable=True)

    __table_args__ = (Index("ix_events_project_kind_id", "project_id", "kind", "id"),)


class DBAuditLog(Base):
    """Immutable who-did-what trail for mutating API calls (trust/enterprise surface)."""
    __tablename__ = "audit_log"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime, default=utcnow_naive, nullable=False)
    username = Column(String, nullable=True)  # resolved identity; None in Anonymous mode
    action = Column(String, nullable=False)   # e.g. 'commit.push', 'ref.update', 'run.create'
    project_id = Column(String, nullable=True, index=True)
    details = Column(JSON, nullable=True)
    # v1.2.2 audit depth: the HTTP outcome of the mutation (201 created, 409 idempotent
    # duplicate, ...) so the trail answers "did it actually land?", not just "was it tried".
    status_code = Column(Integer, nullable=True)
    # Hash-chained by `id`'s own natural order -- no `prev_id` column (unlike
    # policy_packs). Populated by database.py's `_chain_audit_log` before_flush listener,
    # never by a call site. See audit_chain.py for the formula.
    chain_hash = Column(String, nullable=False)
    pruned_prev = Column(String, nullable=True)  # the hash of the pruned row this one followed
    # Optional ed25519 signature over chain_hash (audit_signing.py) -- NULL unless
    # AV_AUDIT_SIGNING_KEY_PATH is configured; absence never blocks chain verification,
    # only signature verification specifically.
    signature = Column(String, nullable=True)

    # username/action indexes support the richer audit filters. Declared here too (not
    # just in the migration) so this model stays the single source of truth
    # `_heal_legacy_indexes` diffs an adopted volume against.
    __table_args__ = (
        Index("ix_audit_ts", "ts"),
        Index("ix_audit_log_username", "username"),
        Index("ix_audit_log_action", "action"),
    )

"""The tables of the research area."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String

from av_server.tablebase import Base, utcnow_naive


class DBCausalLink(Base):
    """An agent-authored (or verified) claim: this change CAUSED that metric delta
    (todo.md E.21) — explicit, beyond `parent_run_id`'s bare lineage pointer."""
    __tablename__ = "causal_links"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    cause_type = Column(String, nullable=False)  # "change_set" | "commit"
    cause_ref = Column(String, nullable=False, index=True)
    effect_metric = Column(String, nullable=False)
    effect_delta = Column(Float, nullable=True)
    verified = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

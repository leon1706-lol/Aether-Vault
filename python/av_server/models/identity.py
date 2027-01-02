"""Projects. Workspaces, users and their sign-ins are tables of the accounts area."""
from sqlalchemy import Column, DateTime, ForeignKey, String

from av_server.tablebase import Base, utcnow_naive


class DBProject(Base):
    """The tenant that owns a `project_id`. Was purely virtual before v1.3.2 — `av init`
    mints `project_id` client-side and no server-side row ever existed for it (`GET
    /api/projects` was a `GROUP BY DBCommit.project_id`, see av_areas/vault/server/repository.py::list_projects).
    `id` reuses the existing free-text project_id string verbatim — no rename anywhere
    else in the schema. First writer for an unseen project_id claims it for their tenant
    (`_enforce_project_tenant()`, server.py) — this table is lazily populated, not
    pre-provisioned, matching `av init`'s zero-ceremony flow."""
    __tablename__ = "projects"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    archived_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)  # in the trash until purged

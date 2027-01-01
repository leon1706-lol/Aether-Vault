"""Tables of the governance area: legal holds and the trash. The audit trail stays with the server, which writes it."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text

from av_server.tablebase import Base, _created, _key, _tenant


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


class DBTrashItem(Base):
    __tablename__ = "trash"

    id = _key()
    tenant_id = _tenant()
    kind = Column(String, nullable=False)  # project | branch
    name = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    deleted_by = Column(String, nullable=False)
    deleted_at = _created()
    purge_at = Column(DateTime, nullable=False, index=True)
    restored_at = Column(DateTime, nullable=True)
    purged_at = Column(DateTime, nullable=True)

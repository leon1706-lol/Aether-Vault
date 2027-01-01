"""The one way the server writes the audit trail. `database.py` fills in the tenant and time, and chains and signs the
rows when they are flushed."""
from __future__ import annotations

import itertools
import os

from .models import DBAuditLog

ENABLED = os.environ.get("AV_AUDIT_LOG", "1") not in ("", "0", "false")
_order = itertools.count()  # rows of one flush are chained in the order they were made


def audit(db, who: str | None, action: str, tenant_id: str | None = None, details: dict | None = None,
          status_code: int | None = 200, *, project_id: str | None = None) -> None:
    """One row. Without `tenant_id` it gets the session's tenant."""
    row = DBAuditLog(username=who, action=action, tenant_id=tenant_id, project_id=project_id, details=details,
                     status_code=status_code)
    row._chain_seq = next(_order)
    db.add(row)


def request_audit(db, username: str | None, action: str, project_id: str | None, details: dict | None = None,
                  status_code: int | None = None) -> None:
    """The trail of requests that change repository data and sign-ins; `AV_AUDIT_LOG=0` switches it off."""
    if ENABLED:
        audit(db, username, action, details=details, status_code=status_code, project_id=project_id)

"""Part of the registry server: quota."""


from sqlalchemy.ext.asyncio import AsyncSession
from ..models import DEFAULT_TENANT_ID
from fastapi import HTTPException, Request
from ..database import TENANCY_ENFORCE
from .auth import _principal
from .. import edition, plan_state


async def _quota_of(request: Request, db: AsyncSession) -> tuple[str, int | None]:
    """The workspace an upload counts against and its byte limit (None = no limit)."""
    # Without enforcement the database sees every writer as the default workspace.
    tenant_id = (db.info.get("tenant_id") if TENANCY_ENFORCE else None) or DEFAULT_TENANT_ID
    if edition.is_cloud() and tenant_id == DEFAULT_TENANT_ID:
        return tenant_id, None
    state = await plan_state.state_of(tenant_id, _principal(request).platform_role)
    return tenant_id, state.storage_limit if state else None


def _storage_full() -> HTTPException:
    return HTTPException(status_code=403, detail={"error": "plan_required", "reason": "storage_full"})

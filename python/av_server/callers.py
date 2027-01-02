"""Who is asking, and what they may do. The middleware has put the principal and the scopes on the request."""
from __future__ import annotations

from typing import Any, NamedTuple

from fastapi import HTTPException, Request

from . import authz
from .database import DEFAULT_TENANT_ID


class Caller(NamedTuple):
    principal: Any
    tenant_id: str
    name: str  # "anonymous" without a sign-in


def caller(request: Request) -> Caller:
    principal = getattr(request.state, "principal", None)
    return Caller(principal,
                  principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID,
                  principal.username if principal and principal.username else "anonymous")


def tenant_and_name(request: Request) -> tuple[str, str]:
    who = caller(request)
    return who.tenant_id, who.name


def require(request: Request, scope: str) -> None:
    if not authz.has_scope(getattr(request.state, "scopes", None), scope):
        raise HTTPException(status_code=403, detail=f"scope_denied: {scope} is required")

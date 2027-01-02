"""Part of the registry server: tenants."""


from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from av_server.models import DBApiToken, DBTenant, DEFAULT_TENANT_ID, _new_uuid, utcnow_naive
from av_server.services.settings import TOKEN_DEFAULT_TTL_DAYS
from av_server.audit import request_audit as _audit
from av_server.services.auth import _effective_tenant_id, _identity, _principal, _require_can_grant, _revoked, _tenant_status_cache, require_scope
from av_server import access, entitlements, identity as identity_module
from av_server.database import get_session
from sqlalchemy import or_, select
from datetime import timedelta
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# v1.3.2 — Enterprise identity: DB-backed API tokens (`av token`). The remote-
# administrable alternative to `AV_AUTH_USERS`, resolved by
# `identity.py::resolve_db_token` inside `require_token`. `token:write` gates every
# mutation here -- creating/revoking a credential is itself an admin action, distinct
# from whatever scopes the MINTED token ends up carrying.
# ---------------------------------------------------------------------------

def _token_row_dict(row: DBApiToken) -> dict:
    return {
        "id": row.id, "name": row.name, "prefix": row.prefix,
        "user_id": row.user_id, "scopes": row.scopes,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/api/tokens", dependencies=[Depends(require_scope("token:write"))])
async def create_api_token(request: Request, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_session)):
    """Mints a new DB-backed bearer token, scoped to the CALLER's own tenant -- never a
    tenant merely named in the body, so a caller can only ever grow their own tenant's
    credential surface. The plaintext token is returned exactly once, here, and never
    again -- only its sha256 and an 8-char display prefix are persisted.
    """
    import secrets as secrets_module

    principal = _principal(request)
    # A genuinely Anonymous server (no AV_API_TOKEN/AV_AUTH_USERS at all) resolves every
    # caller to `anonymous_principal()`, `tenant_id=None`. Anonymous mode implicitly means
    # "there is exactly one tenant" (same reasoning `env_principal()` applies), so a token
    # minted with no resolved tenant falls back to the default tenant, not a hard failure.
    tenant_id = principal.tenant_id or DEFAULT_TENANT_ID

    name = body.get("name")
    if not name or not isinstance(name, str):
        raise HTTPException(status_code=422, detail="name is required")
    scopes = body.get("scopes")
    if scopes is not None and not (isinstance(scopes, list) and all(isinstance(s, str) for s in scopes)):
        raise HTTPException(status_code=422, detail="scopes must be a list of strings")
    if scopes:
        await _require_can_grant(request, db, scopes, "token.create")
    if scopes and "scim" in scopes:
        await entitlements.require_feature(db, tenant_id, "scim")
    expires_at = None
    if body.get("expires_in_days") is not None:
        try:
            days = int(body["expires_in_days"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expires_in_days must be an integer")
        if days < 1:
            raise HTTPException(status_code=422, detail="expires_in_days must be at least 1 (use no_expiry for a token that never expires)")
        expires_at = utcnow_naive() + timedelta(days=days)
    elif not body.get("no_expiry") and TOKEN_DEFAULT_TTL_DAYS > 0:
        expires_at = utcnow_naive() + timedelta(days=TOKEN_DEFAULT_TTL_DAYS)

    raw_token = secrets_module.token_urlsafe(32)
    row = DBApiToken(
        id=_new_uuid(), tenant_id=tenant_id, user_id=principal.user_id,
        name=name, token_hash=identity_module.hash_token(raw_token),
        prefix=raw_token[:8], scopes=scopes, expires_at=expires_at,
        created_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    _audit(db, _identity(request), "token.create", None,
           {"token_id": row.id, "name": name, "scopes": scopes}, status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id, "token": raw_token,
            "prefix": row.prefix, "expires_at": expires_at.isoformat() if expires_at else None}


@router.get("/api/tokens", dependencies=[Depends(require_scope("token:write"))])
async def list_api_tokens(request: Request, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                          db: AsyncSession = Depends(get_session)):
    """Lists tokens for the CALLER's own tenant only -- never the token hash itself, only
    the display `prefix`. Anonymous-mode callers see the default tenant's tokens, the
    same fallback `create_api_token` uses to mint them."""
    principal = _principal(request)
    tenant_id = principal.tenant_id or DEFAULT_TENANT_ID
    rows = (await db.execute(
        select(DBApiToken).where(DBApiToken.tenant_id == tenant_id)
        .order_by(DBApiToken.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {"tokens": [_token_row_dict(r) for r in rows]}


@router.post("/api/tokens/{token_id}/revoke", dependencies=[Depends(require_scope("token:write"))])
async def revoke_api_token(token_id: str, request: Request,
                           db: AsyncSession = Depends(get_session)):
    """Revokes immediately for any FUTURE resolution; a copy already cached by
    `identity.py`'s TTL cache can outlive this by up to `AV_AUTH_CACHE_TTL_SECS`, since
    the server never stores the plaintext token the cache is keyed on."""
    principal = _principal(request)
    tenant_id = principal.tenant_id or DEFAULT_TENANT_ID
    row = (await db.execute(
        select(DBApiToken).where(DBApiToken.id == token_id)
    )).scalar_one_or_none()
    if not row or row.tenant_id != tenant_id:
        # 404, not 403: a token in another tenant is treated as not existing, not as a
        # permission you lack -- the same information-hiding tradeoff applied elsewhere.
        raise HTTPException(status_code=404, detail="Token not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow_naive()
        _audit(db, _identity(request), "token.revoke", None,
               {"token_id": token_id}, status_code=200)
        await db.commit()
        await _revoked([row.token_hash])
    return {"status": "revoked", "id": token_id}


@router.post("/api/tenants", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def create_tenant(request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Provisions a NEW tenant -- a platform-level bootstrap operation, deliberately
    left behind the same `admin` scope every other admin route uses rather than
    inventing a separate "platform superadmin" identity tier."""
    slug = body.get("slug")
    name = body.get("name")
    if not slug or not isinstance(slug, str) or not name or not isinstance(name, str):
        raise HTTPException(status_code=422, detail="slug and name are required")
    existing = (await db.execute(select(DBTenant).where(DBTenant.slug == slug))).scalar_one_or_none()
    if existing:
        return {"status": "exists", "id": existing.id, "slug": existing.slug}
    row = DBTenant(id=_new_uuid(), slug=slug, name=name, status="active", created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "tenant.create", None, {"tenant_id": row.id, "slug": slug},
           status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id, "slug": slug}


@router.get("/api/tenants/me")
async def get_my_tenant(request: Request, db: AsyncSession = Depends(get_session)):
    """The caller's own tenant -- needs no scope beyond being authenticated at all,
    matching the "reads need no scope" precedent elsewhere in this file."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(select(DBTenant).where(DBTenant.id == tenant_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return {"id": row.id, "slug": row.slug, "name": row.name, "status": row.status}


def _tenant_row_dict(row: DBTenant) -> dict:
    return {"id": row.id, "slug": row.slug, "name": row.name, "status": row.status,
            "settings": row.settings or {},
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "suspended_at": row.suspended_at.isoformat() if row.suspended_at else None}


async def _tenant_by_ref(db: AsyncSession, tenant_ref: str) -> DBTenant:
    """A tenant by id or slug; 404 when neither matches."""
    row = (await db.execute(
        select(DBTenant).where(or_(DBTenant.id == tenant_ref, DBTenant.slug == tenant_ref))
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return row


@router.get("/api/tenants", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def list_tenants(limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                       status: Optional[str] = Query(None, pattern="^(active|suspended)$"),
                       db: AsyncSession = Depends(get_session)):
    """Every tenant on the registry (platform-level, like `create_tenant`)."""
    stmt = select(DBTenant)
    if status:
        stmt = stmt.where(DBTenant.status == status)
    rows = (await db.execute(stmt.order_by(DBTenant.created_at, DBTenant.slug).limit(limit).offset(offset))).scalars().all()
    return {"tenants": [_tenant_row_dict(r) for r in rows]}


@router.get("/api/tenants/{tenant_ref}", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_tenant(tenant_ref: str, db: AsyncSession = Depends(get_session)):
    return _tenant_row_dict(await _tenant_by_ref(db, tenant_ref))


@router.patch("/api/tenants/{tenant_ref}", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def update_tenant(tenant_ref: str, request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Renames a tenant and/or replaces its `settings` (quotas, metadata). The slug and id
    never change: every row and audit entry refers to them."""
    allowed = {"name", "settings"}
    unknown = sorted(set(body) - allowed)
    if unknown or not body:
        raise HTTPException(status_code=422, detail=f"patch takes only {sorted(allowed)}; got {unknown or 'nothing'}")
    row = await _tenant_by_ref(db, tenant_ref)
    changed: Dict[str, Any] = {}
    if "name" in body:
        if not isinstance(body["name"], str) or not body["name"].strip():
            raise HTTPException(status_code=422, detail="name must be a non-empty string")
        row.name = body["name"].strip()
        changed["name"] = row.name
    if "settings" in body:
        if not isinstance(body["settings"], dict):
            raise HTTPException(status_code=422, detail="settings must be an object")
        row.settings = body["settings"]
        changed["settings"] = sorted(body["settings"])
    _audit(db, _identity(request), "tenant.update", None, {"tenant_id": row.id, "changed": changed}, status_code=200)
    await db.commit()
    return _tenant_row_dict(row)


async def _set_tenant_status(db: AsyncSession, request: Request, tenant_ref: str, status: str) -> dict:
    row = await _tenant_by_ref(db, tenant_ref)
    if row.id == DEFAULT_TENANT_ID and status == "suspended":
        raise HTTPException(status_code=422, detail="the default tenant cannot be suspended")
    if row.status != status:
        row.status = status
        row.suspended_at = utcnow_naive() if status == "suspended" else None
        _audit(db, _identity(request), f"tenant.{'suspend' if status == 'suspended' else 'resume'}", None,
               {"tenant_id": row.id, "slug": row.slug}, status_code=200)
        await db.commit()
    _tenant_status_cache.pop(row.id, None)  # takes effect at once in this process
    return _tenant_row_dict(row)


@router.get("/api/tenants/{tenant_ref}/entitlements", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_entitlements(tenant_ref: str, db: AsyncSession = Depends(get_session)):
    row = await _tenant_by_ref(db, tenant_ref)
    return {"tenant_id": row.id, "slug": row.slug, "entitlements": entitlements.of(row.settings),
            "known_features": list(entitlements.FEATURES), "plans": sorted(entitlements.PLANS)}


@router.put("/api/tenants/{tenant_ref}/entitlements", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def set_entitlements(tenant_ref: str, request: Request, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_session)):
    """Sets a tenant's plan, seat limit and enabled features; `{"plan": null}` removes the record (unrestricted)."""
    row = await _tenant_by_ref(db, tenant_ref)
    try:
        row.settings = entitlements.with_entitlements(row.settings, None if body.get("plan", "") is None else body)
    except entitlements.EntitlementError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _audit(db, _identity(request), "tenant.entitlements", None,
           {"tenant_id": row.id, "entitlements": entitlements.of(row.settings)}, status_code=200)
    await db.commit()
    return {"tenant_id": row.id, "slug": row.slug, "entitlements": entitlements.of(row.settings)}


@router.post("/api/tenants/{tenant_ref}/suspend", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def suspend_tenant(tenant_ref: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Every credential of the tenant then answers 403 `tenant_denied` until `resume`."""
    return await _set_tenant_status(db, request, tenant_ref, "suspended")


@router.post("/api/tenants/{tenant_ref}/resume", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def resume_tenant(tenant_ref: str, request: Request, db: AsyncSession = Depends(get_session)):
    return await _set_tenant_status(db, request, tenant_ref, "active")

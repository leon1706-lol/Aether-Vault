"""Part of the registry server: users."""


import re
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Body, Depends, HTTPException, Query, Request
from av_server.models import DBApiToken, DBRole, DBRoleBinding, DBUser, _new_uuid, utcnow_naive
from av_server.audit import request_audit as _audit
from av_server.services.auth import _effective_tenant_id, _identity, _principal, _require_can_grant, _revoked, require_scope
from av_server import access, authz as authz_module, entitlements
from av_server.database import get_session
from sqlalchemy import or_, select
from fastapi import APIRouter


router = APIRouter()


def _user_row_dict(row: DBUser) -> dict:
    return {"id": row.id, "username": row.username, "email": row.email,
            "display_name": row.display_name, "status": row.status, "source": row.source,
            "external_id": row.external_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "last_login_at": row.last_login_at.isoformat() if row.last_login_at else None}


@router.post("/api/users", dependencies=[Depends(require_scope("user:write"))])
async def create_user(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    """Provisions a LOCAL user (source='local') directly -- the manual counterpart to
    JIT provisioning via SSO login or SCIM, for operators who want to create accounts
    by hand."""
    tenant_id = _effective_tenant_id(request)
    username = body.get("username")
    if not username or not isinstance(username, str):
        raise HTTPException(status_code=422, detail="username is required")
    existing = (await db.execute(
        select(DBUser).where(DBUser.tenant_id == tenant_id, DBUser.username == username)
    )).scalar_one_or_none()
    if existing:
        return {"status": "exists", "id": existing.id}
    await entitlements.require_seat(db, tenant_id)
    row = DBUser(
        id=_new_uuid(), tenant_id=tenant_id, username=username,
        email=body.get("email"), display_name=body.get("display_name"),
        source="local", created_at=utcnow_naive(), updated_at=utcnow_naive(),
    )
    db.add(row)
    _audit(db, _identity(request), "user.create", None, {"user_id": row.id, "username": username},
           status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id}


@router.get("/api/users", dependencies=[Depends(require_scope("user:write"))])
async def list_users(request: Request, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBUser).where(DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None))
        .order_by(DBUser.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {"users": [_user_row_dict(r) for r in rows]}


@router.post("/api/users/{user_id}/suspend", dependencies=[Depends(require_scope("user:write"))])
async def suspend_user(user_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Sets status='suspended' (never a hard delete, since audit/authorship attribution
    must survive) and revokes every live session AND api_token for this user, so
    suspension takes effect immediately."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBUser).where(DBUser.id == user_id, DBUser.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    await access.refuse_losing_last_admin(db, tenant_id, row.id, "suspend")
    row.status = "suspended"
    row.updated_at = utcnow_naive()
    from av_server.models import DBSession as _DBSession

    now = utcnow_naive()
    await db.execute(
        DBApiToken.__table__.update()
        .where(DBApiToken.user_id == user_id, DBApiToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await db.execute(
        _DBSession.__table__.update()
        .where(_DBSession.user_id == user_id, _DBSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    _audit(db, _identity(request), "user.suspend", None, {"user_id": user_id}, status_code=200)
    await db.commit()
    await _revoked(None)
    return {"status": "suspended", "id": user_id}


@router.get("/api/users/{user_id}", dependencies=[Depends(require_scope("user:write"))])
async def get_user(user_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """One user of the caller's tenant (by id or username), with the roles bound to them."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBUser).where(DBUser.tenant_id == tenant_id, or_(DBUser.id == user_id, DBUser.username == user_id))
        .order_by(DBUser.deleted_at.is_(None).desc())
    )).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    bound = (await db.execute(
        select(DBRole.name).join(DBRoleBinding, DBRoleBinding.role_id == DBRole.id)
        .where(DBRoleBinding.tenant_id == tenant_id, DBRoleBinding.subject_type == "user",
               DBRoleBinding.subject_id == row.id)
    )).scalars().all()
    return {**_user_row_dict(row), "roles": sorted(bound),
            "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None}


@router.delete("/api/users/{user_id}", dependencies=[Depends(require_scope("user:write"))])
async def delete_user(user_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Soft delete: `deleted_at` is set, the username is freed for reuse, every token and
    session is revoked, and the row stays so audit attribution survives. Refuses to delete
    the last admin of a tenant."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBUser).where(DBUser.id == user_id, DBUser.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if not row or row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="User not found")
    await access.refuse_losing_last_admin(db, tenant_id, row.id, "delete")
    from av_server.models import DBSession as _DBSession

    now = utcnow_naive()
    original = row.username
    row.status = "deleted"
    row.deleted_at = now
    row.updated_at = now
    row.username = f"{original}.deleted.{row.id[:8]}"
    row.email = None
    await db.execute(DBApiToken.__table__.update()
                     .where(DBApiToken.user_id == row.id, DBApiToken.revoked_at.is_(None)).values(revoked_at=now))
    await db.execute(_DBSession.__table__.update()
                     .where(_DBSession.user_id == row.id, _DBSession.revoked_at.is_(None)).values(revoked_at=now))
    await db.execute(DBRoleBinding.__table__.delete().where(
        DBRoleBinding.tenant_id == tenant_id, DBRoleBinding.subject_type == "user", DBRoleBinding.subject_id == row.id))
    _audit(db, _identity(request), "user.delete", None, {"user_id": row.id, "username": original}, status_code=200)
    await db.commit()
    await _revoked(None)
    return {"status": "deleted", "id": row.id}


@router.get("/api/roles")
async def list_roles(request: Request, db: AsyncSession = Depends(get_session)):
    """Every role visible to the caller's tenant: the six built-in roles plus any custom
    ones. Needs no scope -- seeing what roles EXIST isn't sensitive; granting one is."""
    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBRole).where(or_(DBRole.tenant_id.is_(None), DBRole.tenant_id == tenant_id))
        .order_by(DBRole.builtin.desc(), DBRole.name)
    )).scalars().all()
    return {"roles": [{"id": r.id, "name": r.name, "description": r.description,
                       "permissions": r.permissions, "builtin": r.builtin} for r in rows]}


@router.get("/api/roles/{role_ref}")
async def get_role(role_ref: str, request: Request, db: AsyncSession = Depends(get_session)):
    """One role visible to the caller's tenant, by name or id."""
    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBRole).where(or_(DBRole.tenant_id.is_(None), DBRole.tenant_id == tenant_id),
                             or_(DBRole.name == role_ref, DBRole.id == role_ref))
        .order_by(DBRole.builtin.desc())
    )).scalars().all()
    if not rows:
        raise HTTPException(status_code=404, detail="Role not found")
    r = rows[0]
    return {"id": r.id, "name": r.name, "description": r.description, "permissions": r.permissions,
            "builtin": r.builtin, "tenant_id": r.tenant_id}


_ROLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")


@router.post("/api/roles", dependencies=[Depends(require_scope("user:write"))])
async def create_role(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    """A custom role: a name plus a subset of the existing scope vocabulary. Built-in roles
    are immutable (their names are reserved), and a role can never carry a scope its
    creator lacks, so creating roles cannot escalate privilege."""
    tenant_id = _effective_tenant_id(request)
    name = body.get("name")
    permissions = body.get("permissions")
    if not isinstance(name, str) or not _ROLE_NAME_RE.match(name):
        raise HTTPException(status_code=422, detail="name must match ^[a-z][a-z0-9_-]{1,39}$")
    if not authz_module.role_name_allowed(name):
        raise HTTPException(status_code=422, detail=f"'{name}' is a built-in role name; built-ins are immutable")
    if not isinstance(permissions, list) or not permissions or not all(isinstance(p, str) for p in permissions):
        raise HTTPException(status_code=422, detail="permissions must be a non-empty list of scope names")
    unknown = authz_module.unknown_scopes(permissions)
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown scope(s): {unknown}; known: {sorted(authz_module.KNOWN_SCOPES)}")
    creator_scopes = getattr(request.state, "scopes", None) or ["*"]
    if not authz_module.can_grant(creator_scopes, permissions):
        _audit(db, _identity(request), "role.create", None,
               {"name": name, "permissions": sorted(set(permissions)), "reason": "exceeds_creator"}, status_code=403)
        await db.commit()
        raise HTTPException(status_code=403, detail={"error": "scope_denied", "reason": "role_exceeds_creator"})
    existing = (await db.execute(
        select(DBRole).where(DBRole.tenant_id == tenant_id, DBRole.name == name)
    )).scalar_one_or_none()
    if existing:
        return {"status": "exists", "id": existing.id}
    row = DBRole(id=_new_uuid(), tenant_id=tenant_id, name=name, description=body.get("description"),
                 permissions=sorted(set(permissions)), builtin=False, created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "role.create", None,
           {"role_id": row.id, "name": name, "permissions": row.permissions}, status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id}


@router.post("/api/role-bindings", dependencies=[Depends(require_scope("user:write"))])
async def create_role_binding(request: Request, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_session)):
    """Grants ROLE to a user/group/token, at tenant or project scope -- see
    `identity.py::_permissions_for_subject` for how this is read back at auth time."""
    tenant_id = _effective_tenant_id(request)
    subject_type = body.get("subject_type")
    subject_id = body.get("subject_id")
    role_id = body.get("role_id")
    if subject_type not in ("user", "group", "token") or not subject_id or not role_id:
        raise HTTPException(status_code=422,
                            detail="subject_type (user|group|token), subject_id, and "
                                   "role_id are required")
    role = (await db.execute(
        select(DBRole).where(DBRole.id == role_id,
                             or_(DBRole.tenant_id.is_(None), DBRole.tenant_id == tenant_id))
    )).scalar_one_or_none()
    if not role:
        raise HTTPException(status_code=422, detail=f"Unknown role '{role_id}' for this tenant")
    await _require_can_grant(request, db, role.permissions, "role_binding.create")
    scope_type = body.get("scope_type", "tenant")
    if scope_type not in ("tenant", "project"):
        raise HTTPException(status_code=422, detail="scope_type must be 'tenant' or 'project'")
    row = DBRoleBinding(
        id=_new_uuid(), tenant_id=tenant_id, subject_type=subject_type, subject_id=subject_id,
        role_id=role_id, scope_type=scope_type, scope_id=body.get("scope_id"),
        created_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    _audit(db, _identity(request), "role_binding.create", None,
           {"subject_type": subject_type, "subject_id": subject_id, "role_id": role_id},
           status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id}


@router.get("/api/role-bindings", dependencies=[Depends(require_scope("user:write"))])
async def list_role_bindings(request: Request, subject_id: Optional[str] = None,
                             limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                             db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    stmt = select(DBRoleBinding).where(DBRoleBinding.tenant_id == tenant_id)
    if subject_id:
        stmt = stmt.where(DBRoleBinding.subject_id == subject_id)
    rows = (await db.execute(stmt.order_by(DBRoleBinding.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {"bindings": [{"id": r.id, "subject_type": r.subject_type, "subject_id": r.subject_id,
                          "role_id": r.role_id, "scope_type": r.scope_type,
                          "scope_id": r.scope_id, "created_by": r.created_by} for r in rows]}


@router.post("/api/role-bindings/{binding_id}/revoke", dependencies=[Depends(require_scope("user:write"))])
async def revoke_role_binding(binding_id: str, request: Request,
                              db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBRoleBinding).where(DBRoleBinding.id == binding_id, DBRoleBinding.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Role binding not found")
    if row.subject_type == "user":
        admins = await access.admin_user_ids(db, tenant_id)
        remaining = await access.admin_user_ids(db, tenant_id, without_binding=binding_id)
        if row.subject_id in admins and not remaining:
            raise HTTPException(status_code=422, detail="cannot remove the role of the last admin of this tenant")
    await db.execute(DBRoleBinding.__table__.delete().where(DBRoleBinding.id == binding_id))
    _audit(db, _identity(request), "role_binding.revoke", None,
           {"binding_id": binding_id}, status_code=200)
    await db.commit()
    return {"status": "revoked", "id": binding_id}


@router.get("/api/auth/whoami")
async def auth_whoami(request: Request) -> Dict[str, Any]:
    """`av whoami`'s data source. No scope required -- the whole point is telling ANY
    caller, including a genuinely anonymous one, what identity the server resolved them as."""
    principal = _principal(request)
    return {
        "username": principal.username,
        "tenant_id": principal.tenant_id,
        "auth_method": principal.auth_method,
        "scopes": principal.scopes,
        "role_names": principal.role_names,
        "user_id": principal.user_id,
    }

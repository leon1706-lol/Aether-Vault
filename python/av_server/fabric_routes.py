"""The registry as the authority of an AV Driver cache fabric: it certifies nodes, keeps the member list and signs the
grants a node shows a neighbour. A grant names a project and a commit; every route that names a project passes the
ordinary project and tenant checks."""
from __future__ import annotations

import time

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select

from av_engine import fabric as authority

from .database import get_session
from .models import DBCommit, DBFabricAuthority, DBFabricMember, utcnow_naive
from .sso_crypto import decrypt_value, encrypt_value
from .audit import audit as _audit
from .callers import caller as _caller
from .workload import _admin, _need, _NAME, _HEX, reachable

router = APIRouter()


async def _authority(db, tenant_id: str) -> DBFabricAuthority:
    row = await db.get(DBFabricAuthority, tenant_id)
    if row is None:
        cert, key = authority.new_authority()
        private, public = authority.new_signer()
        row = DBFabricAuthority(tenant_id=tenant_id, ca_cert=cert, ca_key=encrypt_value(key), signer=encrypt_value(private),
                                signer_public=public)
        db.add(row)
        await db.flush()
    return row


async def _members(db, tenant_id: str) -> list[dict]:
    rows = (await db.execute(select(DBFabricMember).where(DBFabricMember.tenant_id == tenant_id)
                             .order_by(DBFabricMember.name))).scalars().all()
    now = utcnow_naive()
    return [{"name": r.name, "address": r.address, "fingerprint": r.fingerprint, "revoked": r.revoked,
             "silent_seconds": max(0, int((now - r.seen_at).total_seconds()))} for r in rows]


@router.post("/api/fabric/join", status_code=201)
async def join(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """An admin adds a node: its public key is certified, and it learns the group."""
    tenant_id, who = _admin(request)
    name, address = _need(body, "name", _NAME), _need(body, "address")
    group = await _authority(db, tenant_id)
    public = body.get("public_key")
    try:
        cert = authority.certify(group.ca_cert, decrypt_value(group.ca_key), str(public))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"public_key is not a node key: {exc}") from exc
    row = await db.get(DBFabricMember, (tenant_id, name))
    if row is None:
        row = DBFabricMember(tenant_id=tenant_id, name=name, created_by=who)
        db.add(row)
    row.address, row.fingerprint, row.seen_at, row.revoked = address, authority.fingerprint(cert), utcnow_naive(), False
    _audit(db, who, "fabric.join", tenant_id, {"name": name, "address": address})
    await db.flush()
    found = {"certificate": cert, "authority": group.ca_cert, "grant_key": group.signer_public, "members": await _members(db, tenant_id)}
    await db.commit()
    return found


@router.post("/api/fabric/heartbeat")
async def heartbeat(request: Request, body: dict = Body(...), db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    row = await db.get(DBFabricMember, (tenant_id, _need(body, "name", _NAME)))
    if row is None or row.revoked:
        raise HTTPException(status_code=404, detail="this node is not a member")
    row.address, row.seen_at = _need(body, "address"), utcnow_naive()
    await db.flush()
    found = {"members": await _members(db, tenant_id)}
    await db.commit()
    return found


@router.get("/api/fabric/members")
async def members(request: Request, db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    return await _members(db, tenant_id)


@router.delete("/api/fabric/members/{name}")
async def revoke(name: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _admin(request)
    row = await db.get(DBFabricMember, (tenant_id, name))
    if row is None:
        raise HTTPException(status_code=404, detail=f"no node is named '{name}'")
    row.revoked = True
    _audit(db, who, "fabric.revoke", tenant_id, {"name": name})
    await db.commit()
    return {"revoked": name}


async def _commit_of(db, tenant_id: str, project_id: str, commit: str) -> DBCommit:
    row = None
    if _HEX.match(commit):
        row = (await db.execute(select(DBCommit).where(DBCommit.hash == commit, DBCommit.project_id == project_id,
                                                       DBCommit.tenant_id == tenant_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such commit in this project")
    return row


@router.post("/api/fabric/grant")
async def grant(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """For a reader of the project: a signed, short-lived statement a node shows its neighbours."""
    _, tenant_id, _who = _caller(request)
    project_id, commit = _need(body, "project_id"), _need(body, "commit", _HEX)
    await _commit_of(db, tenant_id, project_id, commit)
    group = await _authority(db, tenant_id)
    found = authority.sign_grant(decrypt_value(group.signer), project_id, commit, int(time.time()))
    await db.commit()
    return found


@router.get("/api/fabric/commits/{commit}")
async def commit_objects(commit: str, project_id: str, request: Request, db=Depends(get_session)):
    """The objects of a commit, so that a node can tell what a grant for it covers."""
    from .services.trees import resolve_tree

    _, tenant_id, _who = _caller(request)
    row = await _commit_of(db, tenant_id, project_id, commit)
    return {"objects": sorted(await reachable(db, row, resolve_tree))}

"""AV Driver on the registry: a cluster's service-account token becomes a read-only credential for one project that lives at
most 15 minutes; named mount profiles; and audited mount events when the company asks for them."""
from __future__ import annotations

import os
import re
import secrets
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select

from . import authz, netguard, org_rules, rate_limit, workload_rules
from .database import get_session, system_session_factory
from .identity import Principal, hash_token
from .models import (DBAuditLog, DBCommit, DBProject, DBTenant, DBWorkloadBinding, DBWorkloadIssuer, DBWorkloadProfile, DBWorkloadToken,
                     DEFAULT_TENANT_ID, utcnow_naive)

router = APIRouter()
PREFIX = "avw_"
TOKEN_SECONDS = 900
ALGORITHMS = ["RS256", "ES256"]
KEY_CACHE_S = 600
# Exchanges per client address, also without any other limit set: the route takes no credential of ours. A node's pods share one.
_limiter = rate_limit.WindowRateLimiter({"workload": rate_limit.parse_limit(os.environ.get("AV_WORKLOAD_TOKEN_LIMIT", "300/minute"))})
EVENTS = ("mount", "unmount", "denied", "overlay-commit")
MODES = ("read-only", "overlay")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_HEX = re.compile(r"^[a-f0-9]{64}$")
_keys: dict[tuple[str, str], tuple[float, dict]] = {}  # (key address, issuer): tenants do not share a lookup
_reachable: OrderedDict[str, frozenset[str]] = OrderedDict()


# -- the credential ----------------------------------------------------------------------------------------------------

def _caller(request: Request) -> tuple[Any, str, str]:
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    return principal, tenant_id, principal.username if principal and principal.username else "anonymous"


def _admin(request: Request) -> tuple[str, str]:
    _, tenant_id, who = _caller(request)
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise HTTPException(status_code=403, detail="scope_denied: admin is required")
    return tenant_id, who


def _audit(db, who: str, action: str, tenant_id: str, details: dict | None = None, status_code: int = 200) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=status_code, tenant_id=tenant_id,
                      ts=utcnow_naive()))


def _system():
    session = system_session_factory()
    session.info["bypass_rls"] = True  # the caller has no tenant yet: that is what is being looked up
    return session


def _key_hosts_allowed() -> set[str]:
    """Cluster API servers usually have private addresses: the operator names those that may be asked for keys."""
    return {h.strip().lower() for h in os.environ.get("AV_WORKLOAD_ISSUER_ALLOW", "").split(",") if h.strip()}


async def _get_json(url: str) -> dict:
    from urllib.parse import urlsplit

    import httpx

    if (urlsplit(url).hostname or "").lower() in _key_hosts_allowed():
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = await client.get(url)
    else:
        async with netguard.GuardedClient() as client:
            response = await client.get(url)
    response.raise_for_status()
    return dict(response.json())


async def _jwks_of(issuer: DBWorkloadIssuer) -> dict:
    if issuer.jwks:
        return dict(issuer.jwks)
    place = (str(issuer.jwks_uri or ""), str(issuer.issuer))
    cached = _keys.get(place)
    if cached and time.time() < cached[0]:
        return cached[1]
    uri = issuer.jwks_uri
    if not uri:
        uri = str((await _get_json(issuer.issuer.rstrip("/") + "/.well-known/openid-configuration"))["jwks_uri"])
    keys = await _get_json(uri)
    _keys[place] = (time.time() + KEY_CACHE_S, keys)
    return keys


async def _claims(token: str, issuer: DBWorkloadIssuer) -> dict | None:
    """The verified claims, or None: signature, issuer, audience and expiry are all checked."""
    import httpx
    import jwt as pyjwt

    try:
        keys = pyjwt.PyJWKSet.from_dict(await _jwks_of(issuer))
        kid = pyjwt.get_unverified_header(token).get("kid")
        key = keys[kid] if kid else keys.keys[0]
        return pyjwt.decode(token, key.key, algorithms=ALGORITHMS, audience=issuer.audience, issuer=issuer.issuer,
                            leeway=workload_rules.LEEWAY_S, options={"require": ["exp", "iss", "aud", "sub"]})
    except (pyjwt.PyJWTError, netguard.BlockedURL, httpx.HTTPError, KeyError, ValueError, IndexError):
        return None


def _subject(claims: dict) -> tuple[str, str]:
    parts = str(claims.get("sub", "")).split(":")
    return (parts[2], parts[3]) if len(parts) == 4 and parts[:2] == ["system", "serviceaccount"] else ("", "")


@router.post("/api/workload/token")
async def exchange(request: Request, body: dict = Body(...)):
    """Unauthenticated by design: the cluster's signed token is the credential. Says only "refused" to anything wrong."""
    import jwt as pyjwt

    wait = _limiter.check(request.client.host if request.client else "unknown", "workload")
    if wait is not None:
        raise HTTPException(status_code=429, detail="too many token exchanges", headers={"Retry-After": str(wait)})
    refused = HTTPException(status_code=401, detail="workload token refused")
    token, project = body.get("token"), body.get("project_id")
    if not isinstance(token, str) or len(token) > 16_384:
        raise refused
    try:
        # only names which keys to check against; the signature is verified below before anything is trusted
        named = pyjwt.decode(token, options={"verify_signature": False}).get("iss")  # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
    except pyjwt.PyJWTError:
        raise refused from None
    async with _system() as db:
        issuers = (await db.execute(select(DBWorkloadIssuer).where(DBWorkloadIssuer.issuer == str(named)))).scalars().all()
        for issuer in issuers:
            claims = await _claims(token, issuer)
            if claims is None:
                continue
            namespace, account = _subject(claims)
            query = select(DBWorkloadBinding).where(DBWorkloadBinding.issuer_id == issuer.id,
                                                    DBWorkloadBinding.namespace == namespace,
                                                    DBWorkloadBinding.service_account == account)
            if project:
                query = query.where(DBWorkloadBinding.project_id == str(project))
            found = (await db.execute(query)).scalars().all()
            if len(found) != 1:  # none, or several projects and none was named
                continue
            binding = found[0]
            if await _suspended(db, binding.tenant_id):
                continue
            now = int(time.time())
            if not workload_rules.may_exchange(True, True, binding.namespace == namespace, binding.service_account == account,
                                               now, int(claims["exp"])):
                continue  # pragma: no cover - the query and the signature check already hold these
            lifetime = max(1, min(TOKEN_SECONDS, int(claims["exp"]) - now))
            secret = PREFIX + secrets.token_urlsafe(32)
            subject = f"{namespace}:{account}"
            await db.execute(delete(DBWorkloadToken).where(DBWorkloadToken.expires_at < utcnow_naive()))
            db.add(DBWorkloadToken(token_hash=hash_token(secret), tenant_id=binding.tenant_id, binding_id=binding.id,
                                   project_id=binding.project_id, subject=subject,
                                   expires_at=utcnow_naive() + timedelta(seconds=lifetime)))
            _audit(db, f"workload:{subject}", "workload.token", binding.tenant_id, {"project_id": binding.project_id})
            name = await _project_name(db, binding.project_id, binding.tenant_id) or binding.project_id
            project_id, limits = binding.project_id, binding.limits or {}
            await db.commit()
            return {"token": secret, "expires_in": lifetime, "project_id": project_id, "project_name": name, "limits": limits}
    raise refused


async def _project_name(db, project_id: str, tenant_id: str) -> str | None:
    """The project's name when it belongs to this tenant. Without tenancy projects exist only through their commits."""
    row = await db.get(DBProject, project_id)
    if row is not None:
        return str(row.name) if row.tenant_id == tenant_id else None
    found = (await db.execute(select(DBCommit.project_name).where(DBCommit.project_id == project_id,
                                                                  DBCommit.tenant_id == tenant_id).limit(1))).first()
    return None if found is None else str(found[0] or project_id)


async def _suspended(db, tenant_id: str) -> bool:
    if tenant_id == DEFAULT_TENANT_ID:
        return False
    status = (await db.execute(select(DBTenant.status).where(DBTenant.id == tenant_id))).scalar_one_or_none()
    return authz.tenant_decision(tenant_id, status or "active") != "allow"


async def resolve(token: str) -> tuple[Principal, str] | None:
    """(principal, project id) of a live workload credential."""
    async with _system() as db:
        row = await db.get(DBWorkloadToken, hash_token(token))
        if row is None or row.expires_at <= utcnow_naive() or await _suspended(db, row.tenant_id):
            return None
        return (Principal(username=f"workload:{row.subject}", tenant_id=row.tenant_id, auth_method="workload",
                          scopes=["read"], granted=[], project_grants={row.project_id: ["read"]}, project_restricted=True),
                row.project_id)


def _collect(node: Any, found: set[str]) -> None:
    """Every object id in a tree: the `hash` of a file, layer or chunk and its `blocks` list, never a name that looks alike."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("hash", "blocks") and isinstance(value, str):
                if _HEX.match(value):
                    found.add(value)
            else:
                _collect(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect(value, found)


async def reachable(db, commit: DBCommit, resolve_tree) -> frozenset[str]:
    """Every object a commit holds: files, layers, chunks and checksum lists."""
    cached = _reachable.get(commit.hash)
    if cached is None:
        found: set[str] = set()
        _collect(await resolve_tree(db, commit.root_tree_hash) if commit.root_tree_hash else {}, found)
        cached = _reachable[commit.hash] = frozenset(found)
        while len(_reachable) > 64:
            _reachable.popitem(last=False)
    return cached


async def guard(request: Request, principal: Principal, project_id: str, session_factory, resolve_tree) -> JSONResponse | None:
    """None when this request is allowed for a workload credential; else the answer to send instead. An allow-list: a
    route not named here is refused, whatever it would check itself."""
    path, reading = request.url.path, request.method in ("GET", "HEAD")
    kind, project_ok, granted, inside = workload_rules.OTHER, False, False, False
    parts = path.strip("/").split("/")
    async with session_factory() as db:
        db.info["tenant_id"] = principal.tenant_id
        if path in ("/api/projects", "/api/driver/policy"):
            kind = workload_rules.INFO
        elif path == "/api/refs":
            kind, project_ok = workload_rules.REF, request.query_params.get("project_id") == project_id
        elif parts[:2] == ["api", "refs"] and len(parts) > 3:  # branches and tags are named PROJECT/NAME
            kind, project_ok = workload_rules.REF, parts[2] == project_id
        elif parts[:2] == ["api", "commits"] and len(parts) == 3 and _HEX.match(parts[2]):
            commit = await db.get(DBCommit, parts[2])
            kind, project_ok = workload_rules.COMMIT, commit is not None and commit.project_id == project_id
        elif parts[:2] == ["api", "objects"] and len(parts) == 3 and _HEX.match(parts[2]):
            kind = workload_rules.OBJECT
            named = request.headers.get("x-av-commit", "")
            commit = await db.get(DBCommit, named) if _HEX.match(named) else None
            granted = commit is not None and commit.project_id == project_id
            inside = granted and parts[2] in await reachable(db, commit, resolve_tree)
        if not workload_rules.may_request(reading, kind, project_ok, granted, inside):
            _audit(db, principal.username, "workload.denied", principal.tenant_id, {"path": path}, status_code=403)
            await db.commit()
            return JSONResponse(status_code=403, content={"detail": {"error": "scope_denied", "required_scope": "workload"}})
        if path == "/api/projects":  # only its own project, so names of others do not leak
            name = await _project_name(db, project_id, principal.tenant_id or DEFAULT_TENANT_ID) or project_id
            return JSONResponse({"projects": [{"project_id": project_id, "project_name": name}]})
    return None


# -- administration ----------------------------------------------------------------------------------------------------

def _issuer_out(row: DBWorkloadIssuer) -> dict:
    return {"id": row.id, "name": row.name, "issuer": row.issuer, "audience": row.audience, "jwks_uri": row.jwks_uri,
            "static_keys": bool(row.jwks)}


def _need(body: dict, key: str, pattern: re.Pattern | None = None) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value or len(value) > 500 or (pattern and not pattern.match(value)):
        raise HTTPException(status_code=422, detail=f"{key} is missing or not allowed")
    return value


@router.get("/api/workload/issuers")
async def issuers(request: Request, db=Depends(get_session)):
    tenant_id, _ = _admin(request)
    rows = (await db.execute(select(DBWorkloadIssuer).where(DBWorkloadIssuer.tenant_id == tenant_id))).scalars().all()
    return [_issuer_out(r) for r in rows]


@router.post("/api/workload/issuers", status_code=201)
async def add_issuer(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _admin(request)
    name = _need(body, "name", _NAME)
    url = _need(body, "issuer")
    jwks = body.get("jwks")
    if body.get("jwks_uri") is not None:
        _need(body, "jwks_uri")
    if jwks is not None and not (isinstance(jwks, dict) and isinstance(jwks.get("keys"), list) and jwks["keys"]):
        raise HTTPException(status_code=422, detail="jwks is a key set with at least one key")
    existing = (await db.execute(select(DBWorkloadIssuer.id).where(DBWorkloadIssuer.tenant_id == tenant_id,
                                                                   DBWorkloadIssuer.name == name))).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"there is an issuer '{name}' already")
    row = DBWorkloadIssuer(id=str(uuid.uuid4()), tenant_id=tenant_id, name=name, issuer=url,
                           audience=str(body.get("audience") or "aether-vault"), jwks_uri=body.get("jwks_uri") or None, jwks=jwks,
                           created_by=who)
    db.add(row)
    _audit(db, who, "workload.issuer.add", tenant_id, {"name": name, "issuer": url})
    await db.commit()
    return _issuer_out(row)


async def _issuer_named(db, tenant_id: str, name: str) -> DBWorkloadIssuer:
    row = (await db.execute(select(DBWorkloadIssuer).where(DBWorkloadIssuer.tenant_id == tenant_id,
                                                           DBWorkloadIssuer.name == name))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"no issuer is named '{name}'")
    return row


@router.delete("/api/workload/issuers/{name}")
async def remove_issuer(name: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _admin(request)
    row = await _issuer_named(db, tenant_id, name)
    await db.delete(row)
    _audit(db, who, "workload.issuer.remove", tenant_id, {"name": name})
    await db.commit()
    return {"removed": name}


@router.get("/api/workload/bindings")
async def bindings(request: Request, db=Depends(get_session)):
    tenant_id, _ = _admin(request)
    rows = (await db.execute(select(DBWorkloadBinding, DBWorkloadIssuer.name).join(
        DBWorkloadIssuer, DBWorkloadIssuer.id == DBWorkloadBinding.issuer_id).where(DBWorkloadBinding.tenant_id == tenant_id))).all()
    return [{"id": b.id, "issuer": name, "namespace": b.namespace, "service_account": b.service_account,
             "project_id": b.project_id, "limits": b.limits or {}} for b, name in rows]


@router.post("/api/workload/bindings", status_code=201)
async def bind(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _admin(request)
    issuer = await _issuer_named(db, tenant_id, _need(body, "issuer"))
    namespace, account = _need(body, "namespace", _NAME), _need(body, "service_account", _NAME)
    project_id = _need(body, "project_id")
    if await _project_name(db, project_id, tenant_id) is None:
        raise HTTPException(status_code=404, detail="no such project")
    limits = body.get("limits")
    if limits is not None and not isinstance(limits, dict):
        raise HTTPException(status_code=422, detail="limits is an object")
    existing = (await db.execute(select(DBWorkloadBinding.id).where(
        DBWorkloadBinding.issuer_id == issuer.id, DBWorkloadBinding.namespace == namespace,
        DBWorkloadBinding.service_account == account, DBWorkloadBinding.project_id == project_id))).first()
    if existing:
        raise HTTPException(status_code=409, detail="this binding exists already")
    row = DBWorkloadBinding(id=str(uuid.uuid4()), tenant_id=tenant_id, issuer_id=issuer.id, namespace=namespace,
                            service_account=account, project_id=project_id, limits=limits, created_by=who)
    db.add(row)
    _audit(db, who, "workload.bind", tenant_id, {"namespace": namespace, "service_account": account, "project_id": project_id})
    await db.commit()
    return {"id": row.id}


@router.delete("/api/workload/bindings/{binding_id}")
async def unbind(binding_id: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _admin(request)
    row = await db.get(DBWorkloadBinding, binding_id)
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="no such binding")
    await db.delete(row)  # its credentials go with it
    _audit(db, who, "workload.unbind", tenant_id, {"id": binding_id})
    await db.commit()
    return {"removed": binding_id}


@router.get("/api/driver/profiles")
async def profiles(request: Request, db=Depends(get_session)):
    _, tenant_id, _ = _caller(request)
    rows = (await db.execute(select(DBWorkloadProfile).where(DBWorkloadProfile.tenant_id == tenant_id))).scalars().all()
    return [{"name": r.name, "project_id": r.project_id, "refs": r.refs, "mode": r.mode, "limits": r.limits or {}} for r in rows]


@router.put("/api/driver/profiles/{name}")
async def set_profile(name: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _admin(request)
    refs, mode, limits = body.get("refs"), body.get("mode", "read-only"), body.get("limits")
    if not _NAME.match(name) or mode not in MODES or (limits is not None and not isinstance(limits, dict)) \
            or not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r for r in refs):
        raise HTTPException(status_code=422, detail="a profile has a name, refs, a mode (read-only or overlay) and limits")
    project = _need(body, "project_id")
    row = await db.get(DBWorkloadProfile, (tenant_id, name))
    if row is None:
        db.add(DBWorkloadProfile(tenant_id=tenant_id, name=name, project_id=project, refs=refs, mode=mode, limits=limits,
                                 created_by=who))
    else:
        row.project_id, row.refs, row.mode, row.limits, row.created_by = project, refs, mode, limits, who
    _audit(db, who, "driver.profile.set", tenant_id, {"name": name})
    await db.commit()
    return {"name": name}


@router.delete("/api/driver/profiles/{name}")
async def remove_profile(name: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _admin(request)
    row = await db.get(DBWorkloadProfile, (tenant_id, name))
    if row is None:
        raise HTTPException(status_code=404, detail="no such profile")
    await db.delete(row)
    _audit(db, who, "driver.profile.remove", tenant_id, {"name": name})
    await db.commit()
    return {"removed": name}


@router.get("/api/driver/policy")
async def policy(request: Request, db=Depends(get_session)):
    _, tenant_id, _ = _caller(request)
    rules = await org_rules.of(db, tenant_id)
    return {"policy": (rules or {}).get("driver")}


@router.post("/api/driver/events")
async def event(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """Recorded only when the company rule `audit_mounts` is on; the client tells the user when it is."""
    _, tenant_id, who = _caller(request)
    rules = ((await org_rules.of(db, tenant_id)) or {}).get("driver") or {}
    if not rules.get("audit_mounts"):
        return {"recorded": False}
    name = body.get("event")
    if name not in EVENTS:
        raise HTTPException(status_code=422, detail=f"event is one of: {', '.join(EVENTS)}")
    details = {k: str(body[k])[:200] for k in ("mount_id", "project_id", "commit", "mode", "name", "host") if body.get(k)}
    _audit(db, who, f"driver.{name}", tenant_id, details, status_code=403 if name == "denied" else 200)
    await db.commit()
    return {"recorded": True}


@router.get("/api/driver/mounts")
async def active_mounts(request: Request, db=Depends(get_session)):
    """Mounts reported and not yet reported as ended (the last 30 days); empty unless `audit_mounts` is on."""
    _, tenant_id, _ = _caller(request)
    rules = ((await org_rules.of(db, tenant_id)) or {}).get("driver") or {}
    if not rules.get("audit_mounts"):
        return []
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    rows = (await db.execute(select(DBAuditLog).where(
        DBAuditLog.tenant_id == tenant_id, DBAuditLog.action.in_(("driver.mount", "driver.unmount")), DBAuditLog.ts >= since)
        .order_by(DBAuditLog.id))).scalars().all()
    found: dict[str, dict] = {}
    for row in rows:
        key = f"{row.username}/{(row.details or {}).get('mount_id', '')}"
        if row.action == "driver.mount":
            found[key] = {**(row.details or {}), "user": row.username, "since": row.ts.isoformat()}
        else:
            found.pop(key, None)
    return list(found.values())

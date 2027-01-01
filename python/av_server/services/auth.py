"""Part of the registry server: auth."""


import asyncio
import contextlib
import json
import os
import re
import secrets
import time
from .events import AV_ANOMALY_AUTH_SPIKE_THRESHOLD, AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS, _emit_auth_spike_anomaly, _emit_event, _note_auth_failure
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import DBApiToken, DBProject, DBTenant, DEFAULT_TENANT_ID, utcnow_naive
from fastapi import Depends, HTTPException, Request
from typing import Dict, List, Optional
from fastapi.responses import JSONResponse
from ..database import TENANCY_ENFORCE, async_session_factory, get_session
from ..audit import request_audit as _audit
from .cursors import _parse_iso_dt
from .. import access, authz as authz_module, edition, handoff, identity as identity_module, rate_limit, workload
from ..redis_cache import cache
from datetime import datetime, timezone
from .settings import logger
from .trees import resolve_tree
from sqlalchemy import select


async def _handoff_source_alive(source_hash: str) -> bool:
    """False once the API token or session a hand-off was made from is revoked or expired. A source with no row
    (the shared-secret environment tokens) cannot be revoked here and stays valid."""
    from ..models import DBSession

    async with async_session_factory() as db:
        for model in (DBApiToken, DBSession):
            row = (await db.execute(select(model).where(model.token_hash == source_hash))).scalar_one_or_none()
            if row is not None:
                return row.revoked_at is None and (row.expires_at is None or row.expires_at > utcnow_naive())
    return True


async def _revoked(keys: list[str] | None) -> None:
    """Evicts revoked principals here and tells every other replica to do the same. Redis down = local eviction only;
    the TTL still bounds the other replicas' staleness."""
    identity_module.evict_cached(keys)
    try:
        await cache._client.publish(identity_module.REVOKE_CHANNEL, json.dumps({"keys": keys}))
    except Exception:
        logger.warning("could not broadcast a token revocation; other replicas fall back to the cache TTL")


async def _revocation_listener(retry_secs: float = 5.0) -> None:
    """Applies revocations published by other replicas. Reconnects forever; never raises."""
    while True:
        try:
            pubsub = cache._client.pubsub()
            await pubsub.subscribe(identity_module.REVOKE_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    with contextlib.suppress(ValueError, TypeError):
                        identity_module.evict_cached(json.loads(message["data"]).get("keys"))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("token-revocation listener lost Redis; retrying in %ss", retry_secs)
        await asyncio.sleep(retry_secs)


# app = FastAPI(...) itself is constructed further down, not here -- `_enforce_project_tenant`
# (the global dependency passed to its constructor) must exist BEFORE that call, and it's
# defined after the auth/scope machinery it depends on (`_principal`, `require_scope`).

# --- Authentication ("Protected" mode) ------------------------------------------
# Two credential sources, both optional, both read once at process start:
#   AV_API_TOKEN   the owner's shared secret (legacy single-key mode, still fully valid)
#   AV_AUTH_USERS  JSON map {"username": "token", ...} — per-user access tokens
# A request is authenticated when its Bearer token matches EITHER source; the resolved
# username is stored on request.state.username. Both empty = Anonymous mode.
AV_API_TOKEN = os.environ.get("AV_API_TOKEN", "").strip()

# Always reachable even in Protected mode: health/ready probes must answer with no
# credentials (or the orchestration restarting/checking the server can never succeed),
# and the Swagger/ReDoc docs have no way to attach our custom Bearer header anyway.
_DOC_PATHS = {"/docs", "/openapi.json", "/redoc"}
# The cloud edition serves no interactive docs.
_AUTH_EXEMPT_PATHS = {"/api/health", "/api/ready", "/api/pricing", "/api/workload/token"} | (set() if edition.is_cloud() else _DOC_PATHS)
# Login-flow routes a caller reaches BEFORE holding any credential; each authenticates the
# request itself (state cookie, signed assertion, device code). SAML SLS is open only for a GET carrying a
# SAMLRequest, which the handler accepts on the IdP's signature alone; naming a NameID still needs a credential.
_AUTH_EXEMPT_LOGIN = re.compile(
    r"^/api/(?:auth/(?:handoff/(?:redeem|refresh)|oidc/[^/]+/(?:login|callback)|device/(?:code|verify|token)|saml/[^/]+/(?:metadata|acs))"
    r"|account/(?:options|signup|login|refresh|verify-email|confirm|password/(?:forgot|reset)|sso-options"
    r"|device/(?:code|token)|oauth/(?:exchange|[a-z]+/(?:start|callback)))|billing/webhook/[a-z]+|account/(?:owner-login|owner-reset/(?:request|finish))|public/[A-Za-z0-9_-]+(?:/badge\.svg|/report)?)$")
_SAML_LOGOUT = re.compile(r"^/api/auth/saml/[^/]+/sls$")


def _parse_auth_users(raw: str | None) -> dict[str, dict]:
    """Parses the AV_AUTH_USERS JSON map. Invalid payloads fail startup loudly -- a
    silently ignored auth map would look exactly like Anonymous mode. Each value is
    either a bare token string or an object {"token", "expires_at", "scopes"}; the
    returned dict normalizes to {username: {"token", "expires_at"}} either way, with
    "scopes" added only when the raw value specified one."""
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"AV_AUTH_USERS is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("AV_AUTH_USERS must be a JSON object of {username: token}.")
    users: dict[str, dict] = {}
    for name, val in parsed.items():
        name = str(name).strip()
        if isinstance(val, dict):
            tok = str(val.get("token", "")).strip()
            expires_at = val.get("expires_at")
            expires_at = str(expires_at).strip() if expires_at else None
            scopes_raw = val.get("scopes")
        else:
            tok = str(val).strip()
            expires_at = None
            scopes_raw = None
        if not name or not tok:
            raise RuntimeError("AV_AUTH_USERS entries need non-empty username and token.")
        entry = {"token": tok, "expires_at": expires_at}
        if isinstance(scopes_raw, list) and scopes_raw:
            entry["scopes"] = sorted({str(s).strip() for s in scopes_raw if str(s).strip()})
        users[name] = entry
    return users


_AUTH_USERS = _parse_auth_users(os.environ.get("AV_AUTH_USERS"))


def _is_expired(expires_at: str | None) -> bool:
    if not expires_at:
        return False
    try:
        # _parse_iso_dt normalizes to naive UTC (this schema's storage convention) --
        # comparing against an aware now() would raise and get silently swallowed below.
        return _parse_iso_dt(expires_at, "expires_at") < datetime.now(timezone.utc).replace(tzinfo=None)
    except Exception:
        return False  # an unparseable expiry fails open on parsing, not on auth


def _resolve_identity(supplied_token: str) -> str | None:
    """Bearer token → username ("owner" for the shared secret), or None when unknown OR
    expired. compare_digest on every candidate -- timing-safe even though the map is
    small. Tolerates a bare token string too, not just the normalized dict shape."""
    if AV_API_TOKEN and secrets.compare_digest(supplied_token, AV_API_TOKEN):
        return "owner"  # the shared secret has no expiry concept
    for name, entry in _AUTH_USERS.items():
        token = entry["token"] if isinstance(entry, dict) else entry
        expires_at = entry.get("expires_at") if isinstance(entry, dict) else None
        if secrets.compare_digest(supplied_token, token):
            return None if _is_expired(expires_at) else name
    return None


def _scopes_for_identity(username: str | None) -> list[str]:
    """Scopes for an already-resolved identity — a second, independent step from
    `_resolve_identity()` so that function's return shape never changes. "owner" is
    always unrestricted; a per-user entry's scopes default to `["*"]` when it declared
    none, so no existing deployment loses access to anything it could already reach."""
    if username == "owner":
        return ["*"]
    entry = _AUTH_USERS.get(username) if username else None
    if isinstance(entry, dict):
        scopes = entry.get("scopes")
        if isinstance(scopes, list) and scopes:
            return [str(s) for s in scopes]
    return ["*"]


async def _deny_401(request: Request) -> JSONResponse:
    """A failed credential. Past `AV_AUTH_RATE_LIMIT` failures per client per window the answer becomes 429 +
    Retry-After; a VALID token is never throttled (it never reaches here), so a shared NAT cannot lock out real users."""
    client_host = request.client.host if request.client else "unknown"
    if await _note_auth_failure(f"401:{client_host}"):
        asyncio.create_task(_emit_auth_spike_anomaly(client_host, "unauthenticated"))
    retry_after = (
        await _REDIS_RATE_LIMITER.check(client_host, "auth") if _REDIS_RATE_LIMITER is not None
        else _RATE_LIMITER.check(client_host, "auth")
    )
    if retry_after is not None:
        return JSONResponse(status_code=429, content={"detail": "Too many failed authentication attempts"},
                            headers={"Retry-After": str(retry_after)})
    return JSONResponse(status_code=401, content={"detail": "Invalid or missing API token"})


async def require_token(request: Request, call_next):
    if request.url.path in _AUTH_EXEMPT_PATHS or _AUTH_EXEMPT_LOGIN.match(request.url.path) or (
            request.method == "GET" and "SAMLRequest" in request.query_params and _SAML_LOGOUT.match(request.url.path)):
        return await call_next(request)

    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    has_bearer = scheme.lower() == "bearer" and bool(supplied)
    protected_mode = bool(AV_API_TOKEN or _AUTH_USERS) or edition.require_auth()

    if not has_bearer:
        # No credential presented at all: Anonymous mode's exact pre-v1.3.2 behavior —
        # zero extra work, zero DB round trips, request.state untouched. Protected mode
        # keeps rejecting outright, same as always. (No tenancy check either: with no
        # principal at all, `_enforce_project_tenant`'s own global-dependency no-op
        # covers this — this early return just skips the middleware call entirely.)
        return await call_next(request) if not protected_mode else await _deny_401(request)

    # A Bearer token WAS presented — resolve it through every credential source before
    # deciding, in both Anonymous and Protected mode. This is deliberate: v1.3.2's
    # DB-backed `api_tokens`/`sessions` (identity.py) are meant to work on a server that
    # has never touched AV_API_TOKEN/AV_AUTH_USERS at all — `av token create` should not
    # require also flipping the server into `.env`-based Protected mode first. A
    # deployment that has never created a DB token pays nothing extra beyond this one
    # branch: the two DB lookups below only ever run when a Bearer token is actually on
    # the request, and TTL-cache a "not found" result too, so a repeated bad/foreign
    # token doesn't re-query every request either (identity.py::AUTH_CACHE_TTL_SECS).
    if supplied.startswith(workload.PREFIX):
        # A cluster workload's credential: its own allow-list decides, never the ordinary scopes.
        resolved = await workload.resolve(supplied)
        if resolved is None:
            return await _deny_401(request)
        principal, project_id = resolved
        request.state.username, request.state.scopes, request.state.principal = principal.username, principal.scopes, principal
        refused = await workload.guard(request, principal, project_id, async_session_factory, resolve_tree)
        return refused if refused is not None else await call_next(request)

    identity = _resolve_identity(supplied)
    if identity is not None:
        scopes = _scopes_for_identity(identity)
        request.state.username = identity
        request.state.scopes = scopes
        request.state.principal = identity_module.env_principal(identity, DEFAULT_TENANT_ID, scopes)
        return await call_next(request)

    principal = None
    shared = await handoff.resolve_access(cache._client, supplied, _handoff_source_alive) if supplied.startswith("avh_") else None
    if shared is not None:
        principal = identity_module.Principal(username=shared["username"], tenant_id=shared["tenant_id"],
                                              auth_method="session", scopes=shared["scopes"], granted=shared["granted"])
        request.state.username, request.state.scopes, request.state.principal = principal.username, principal.scopes, principal
        return await call_next(request)
    async with async_session_factory() as db:
        principal = await identity_module.resolve_db_token(db, supplied)
        if principal is None:
            principal = await identity_module.resolve_session(db, supplied)

    if principal is not None:
        request.state.username = principal.username
        request.state.scopes = principal.scopes
        request.state.principal = principal
        return await call_next(request)

    # No source recognized this token. Protected mode rejects, exactly as always.
    # Anonymous mode does NOT reject on an unrecognized token — an unknown/garbage Bearer
    # value must not turn an otherwise-open server into a 401 wall; it behaves exactly as
    # if no credential had been presented (today's Anonymous-mode contract).
    return await _deny_401(request) if protected_mode else await call_next(request)


def require_scope(scope: str):
    """FastAPI dependency factory: denies a route unless the caller's token carries
    `scope` or the wildcard `"*"`. Purely additive -- Anonymous mode or any token with
    no explicit `scopes` list resolves to `["*"]`, so nothing that could already reach a
    route loses access. A denial here is a 403, never `require_token`'s 401: the caller
    authenticated fine, they just lack this one permission."""
    async def _dependency(request: Request, db: AsyncSession = Depends(get_session)) -> None:
        scopes = getattr(request.state, "scopes", None) or ["*"]
        if authz_module.has_scope(scopes, scope):
            return
        identity = getattr(request.state, "username", None)
        _audit(db, identity, "scope.denied", None,
               {"required_scope": scope, "path": request.url.path}, status_code=403)
        if await _note_auth_failure(f"403:{identity or 'unknown'}"):
            await _emit_event(db, None, "anomaly", {
                "type": "auth_spike", "identifier": identity or "unknown",
                "reason": "scope_denied", "threshold": AV_ANOMALY_AUTH_SPIKE_THRESHOLD,
                "window_secs": AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS,
            })
        await db.commit()
        raise HTTPException(
            status_code=403,
            detail={"error": "scope_denied", "required_scope": scope},
        )
    return _dependency


def _principal(request: Request) -> identity_module.Principal:
    """The resolved Principal for this request -- every identity source sets this
    alongside `.username`/`.scopes`. Anonymous mode with no matching credential leaves
    it unset; callers get the anonymous Principal rather than crashing."""
    return getattr(request.state, "principal", None) or identity_module.anonymous_principal()


async def _enforce_project_tenant(
    request: Request,
) -> Optional[str]:
    """The application-layer tenancy guard, wired as a GLOBAL FastAPI dependency rather
    than added to ~80 individual route decorators -- a global dependency runs AFTER
    routing has matched the route and populated `request.path_params`, unlike a
    `BaseHTTPMiddleware` (which sees path params only inside `call_next()`, too late).

    Postgres row-level security is the BACKSTOP behind this, not the reverse: RLS catches
    a genuinely missed case; this is what shapes the actual HTTP response (a clean
    403/404) for the normal case. Gated on `TENANCY_ENFORCE` and a real resolved tenant --
    a genuine no-op otherwise. Resolves `project_id` from path → query → JSON body.

    An UNSEEN `project_id` is lazily claimed for the caller's tenant (first writer wins),
    since project_id is never server-side pre-registered. A project owned by a DIFFERENT
    tenant is denied: a WRITE gets 403 `tenant_denied` (must never silently 404 -- offline-
    queue semantics would quietly lose it); a READ gets a bare 404 (a 403 would turn the
    route into a cross-tenant enumeration oracle).

    Deliberately does NOT take a DB session as a parameter, since being GLOBAL would make
    FastAPI eagerly open one for `/api/health` on every call, breaking its DB-free
    liveness contract -- a session opens by hand, only on the path that needs one.
    """
    if not TENANCY_ENFORCE:
        return None
    principal = _principal(request)
    tenant_id = principal.tenant_id
    if tenant_id is None:
        return None

    project_id = await access.named_project(request)
    if not project_id:
        return None  # route doesn't target a single project (e.g. list_projects)

    async with async_session_factory() as db:
        project = (await db.execute(
            select(DBProject).where(DBProject.id == project_id)
        )).scalar_one_or_none()
        if project is None:
            db.add(DBProject(id=project_id, tenant_id=tenant_id, name=project_id,
                             created_at=utcnow_naive()))
            await db.commit()
            return project_id
        decision = authz_module.project_decision(tenant_id, project.tenant_id, request.method)
        if decision != "allow":
            is_write = decision == "deny"
            _audit(db, _identity(request), "tenant.denied", project_id,
                   {"reason": "cross_tenant_project_id", "method": request.method},
                   status_code=403 if is_write else 404)
            await db.commit()
            if is_write:
                raise HTTPException(status_code=403,
                                    detail={"error": "tenant_denied", "project_id": project_id})
            raise HTTPException(status_code=404, detail="Project not found")
        return project_id


# Tenant status is read at most once per TTL per tenant (suspend/resume in this process
# drops the entry at once), so the guard below costs no query on a hot path.
_TENANT_STATUS_TTL_SECS = float(os.environ.get("AV_TENANT_STATUS_TTL_SECS", "5"))
_tenant_status_cache: Dict[str, tuple[float, str]] = {}

# A suspended tenant's callers can still learn why (and anonymous health probes stay open).
_SUSPENSION_EXEMPT_PATHS = {"/api/health", "/api/ready", "/api/tenants/me", "/api/auth/whoami"}


async def _enforce_tenant_active(request: Request) -> None:
    """Global dependency: every route of a SUSPENDED tenant answers 403 `tenant_denied`
    (exit 22 in the CLI) for that tenant's credentials. Anonymous requests and the default
    tenant's env-token identities are never gated."""
    principal = _principal(request)
    tenant_id = principal.tenant_id
    if tenant_id is None or tenant_id == DEFAULT_TENANT_ID or request.url.path in _SUSPENSION_EXEMPT_PATHS:
        return
    now = time.monotonic()
    cached = _tenant_status_cache.get(tenant_id)
    if cached is None or now - cached[0] > _TENANT_STATUS_TTL_SECS:
        async with async_session_factory() as db:
            status = (await db.execute(select(DBTenant.status).where(DBTenant.id == tenant_id))).scalar_one_or_none()
        cached = (now, status or "active")
        _tenant_status_cache[tenant_id] = cached
    if authz_module.tenant_decision(tenant_id, cached[1]) == "suspended":
        raise HTTPException(status_code=403, detail={"error": "tenant_denied", "reason": "tenant_suspended",
                                                     "tenant_id": tenant_id})


# --- Rate limiting (outermost middleware: floods are rejected before any other work) ---
# Defaults close the one destructive unauthenticated endpoint (GC) while leaving the data
# plane unlimited, since legitimate clients burst (8-worker uploads, thousand-file
# commits) and fixed global caps would false-positive on them.
_RATE_LIMITER = rate_limit.build_limiter_from_env()

# AV_RATE_LIMIT_BACKEND=redis switches to a Redis-backed counter shared across every
# replica, instead of each replica enforcing its own independent in-process window.
_RATE_LIMIT_BACKEND = os.environ.get("AV_RATE_LIMIT_BACKEND", "memory")
_REDIS_RATE_LIMITER = (
    rate_limit.build_redis_limiter_from_env(cache._client)
    if _RATE_LIMIT_BACKEND == "redis" else None
)


def _identity(request: Request) -> str | None:
    return getattr(request.state, "username", None)


# ---------------------------------------------------------------------------
# v1.3.2 — Enterprise identity: tenants, users, roles, role bindings. Every route here
# resolves the tenant to act on from the CALLER's own Principal, never a client-supplied
# tenant_id in the body, so a caller can only ever administer their own tenant. There is
# deliberately no "platform superadmin manages every tenant" surface yet.
# ---------------------------------------------------------------------------

async def _require_can_grant(request: Request, db: AsyncSession, permissions: List[str], action: str) -> None:
    """403 unless the caller holds every permission being handed out, so a user manager cannot make an owner."""
    held = getattr(request.state, "scopes", None) or ["*"]
    wanted = set(permissions or []) - {"read"}
    if "admin" in held:
        wanted.discard("scim")
    if authz_module.can_grant(held, wanted):
        return
    _audit(db, _identity(request), action, None, {"permissions": sorted(wanted), "reason": "exceeds_creator"}, status_code=403)
    await db.commit()
    raise HTTPException(status_code=403, detail={"error": "scope_denied", "reason": "grant_exceeds_creator"})


def _effective_tenant_id(request: Request) -> str:
    return _principal(request).tenant_id or DEFAULT_TENANT_ID

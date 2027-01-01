import asyncio
import collections
import contextlib
import functools
import hashlib
import zlib
import base64
import itertools
import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import String, and_, cast, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware

from .database import (
    TENANCY_ENFORCE,
    app_role_problem,
    async_session_factory,
    get_session,
    get_system_session,
    init_db,
    system_session_factory,
)
from . import access
from . import audit_signing
from .billing import service as billing_service
from . import edition
from . import gc_run
from . import holds
from . import jobs
from . import plan_state
from . import trials
from . import usage
from . import netguard
from av_core import codec as objcodec
from . import pricing
from . import authz as authz_module
from av_core.refnames import validate_ref_name as _validate_ref_name
from av_core.relpath import rel_path_problem
from . import entitlements
from . import handoff
from . import identity as identity_module
from . import metrics
from . import rate_limit
from .models import (
    DBActionLog,
    DBApiToken,
    DBAuditLog,
    DBBlackboardEntry,
    DBBudget,
    DBCanaryResult,
    DBCausalLink,
    DBChangeSet,
    DBCommit,
    DBCritique,
    DBEvalAdapter,
    DBEvalResult,
    DBEvalSuite,
    DBEvent,
    DBImproverVersion,
    DBLessons,
    DBObject,
    DBPlan,
    DBPolicyPack,
    DBProject,
    DBProjectFreeze,
    DBRef,
    DBReview,
    DBRole,
    DBRoleBinding,
    DBRun,
    DBRunCommit,
    DBSandboxJob,
    DBSsoProvider,
    DBStrategyEntry,
    DBTask,
    DBTenant,
    DBToolManifest,
    DBTree,
    DBUser,
    DBWebhook,
    DBWebhookDelivery,
    DEFAULT_TENANT_ID,
    _new_uuid,
    utcnow_naive,
)
from .redis_cache import cache
from .storage import CASStorage
from .sso_crypto import VALUE_PREFIX, decrypt_value, encrypt_value

logger = logging.getLogger("av_server")

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

# Webhook delivery retry worker: failed deliveries persist with a next_retry_at and are
# re-driven on an interval until AV_WEBHOOK_MAX_ATTEMPTS is exhausted → dead-letter.
WEBHOOK_MAX_ATTEMPTS = int(os.environ.get("AV_WEBHOOK_MAX_ATTEMPTS", "5"))
WEBHOOK_RETRY_INTERVAL_SECS = int(os.environ.get("AV_WEBHOOK_RETRY_INTERVAL_SECS", "30"))
# Exponential backoff cap and per-webhook auto-disable threshold.
WEBHOOK_RETRY_MAX_SECS = int(os.environ.get("AV_WEBHOOK_RETRY_MAX_SECS", "3600"))
# 0 = off (default): a webhook never auto-disables regardless of consecutive failures.
WEBHOOK_DISABLE_AFTER = int(os.environ.get("AV_WEBHOOK_DISABLE_AFTER", "20"))

# A new DB token expires after this many days unless the caller passes `expires_in_days` or `no_expiry: true`.
# 0 restores the pre-v1.10.0 behavior (never expires).
TOKEN_DEFAULT_TTL_DAYS = int(os.environ.get("AV_TOKEN_DEFAULT_TTL_DAYS", "90"))
# Terminal-status (delivered/dead) delivery rows are swept with the event retention window.
AUDIT_RETENTION_DAYS = int(os.environ.get("AV_AUDIT_RETENTION_DAYS", "90"))


async def _webhook_retry_worker(interval_secs: float = 30.0):
    """Background loop re-driving due webhook deliveries. Never raises outward — a tick
    that fails logs and retries on the next interval."""
    while True:
        await asyncio.sleep(interval_secs)
        try:
            await process_due_webhook_deliveries()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("webhook retry worker tick failed")


async def _handoff_source_alive(source_hash: str) -> bool:
    """False once the API token or session a hand-off was made from is revoked or expired. A source with no row
    (the shared-secret environment tokens) cannot be revoked here and stays valid."""
    from .models import DBSession

    async with async_session_factory() as db:
        for model in (DBApiToken, DBSession):
            row = (await db.execute(select(model).where(model.token_hash == source_hash))).scalar_one_or_none()
            if row is not None:
                return row.revoked_at is None and (row.expires_at is None or row.expires_at > utcnow_naive())
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Replaces the deprecated @app.on_event("startup") hook.
    edition.check_startup()
    await init_db()
    role_problem = await app_role_problem()
    if role_problem:
        raise RuntimeError(role_problem)
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        await billing_service.assert_can_start(db)
        await price_book.refresh(db)
    await cache.init_filter()
    # Generates the server's audit-signing keypair on first boot if AV_AUDIT_SIGNING_KEY_PATH
    # is set and no key exists yet. A no-op, not a startup failure, when unset/unavailable.
    try:
        audit_signing.ensure_keypair()
    except Exception:
        logger.exception("audit signing keypair setup failed -- continuing without it")
    worker = asyncio.create_task(_webhook_retry_worker(WEBHOOK_RETRY_INTERVAL_SECS))
    listener = asyncio.create_task(_revocation_listener())
    tasks = [worker, listener, asyncio.create_task(price_book.keep_fresh())]
    if jobs.enabled():
        tasks.append(asyncio.create_task(jobs.run_forever({"objects_dir": storage.objects_dir, "run_gc": _scheduled_gc})))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _scheduled_gc(db) -> dict:
    return await gc_run.run_gc(db, storage, cache, grace_seconds=GC_GRACE_SECONDS, isolation=CAS_ISOLATION,
                               event_days=EVENT_RETENTION_DAYS, audit_days=AUDIT_RETENTION_DAYS)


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


@functools.lru_cache(maxsize=1)
def _installed_version() -> str:
    """The real installed package version, from ONE source (importlib.metadata) instead
    of a hardcoded literal that could drift from the actual release. Deliberately NOT
    importing av_cli here -- the server package has never depended on it.

    V1.6.0 (Probleme.md): this ran `importlib.metadata.version()` -- a real filesystem
    scan of installed-package metadata -- on EVERY `/api/health` call, and every client
    (`VaultClient.server_available()`) probes health before every upload. The installed
    version cannot change without restarting this process (a new deploy IS a new process),
    so caching for the process's lifetime is exact, not an approximation -- unlike the
    Bloom Filter's fail-open caching, there is no staleness case to worry about here."""
    try:
        from importlib.metadata import version as _pkg_version

        return _pkg_version("aether-vault-lite")
    except Exception:
        return "unknown"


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


app = FastAPI(title="Aether-Vault Server", version="1.4.0", lifespan=lifespan,
             # Access rules run first, so a refused caller never claims a new project id.
             dependencies=[Depends(access.enforce_access), Depends(_enforce_project_tenant), Depends(_enforce_tenant_active),
                           Depends(access.enforce_plan_state)],
             **({"docs_url": None, "redoc_url": None, "openapi_url": None} if edition.is_cloud() else {}))


# MIDDLEWARE PIPELINE — Starlette runs the LAST-added middleware OUTERMOST, so these
# registrations ARE the architecture; reorder them and you change what browsers and
# floods experience:
#   registration order:  auth  →  CORS  →  rate limit
#   runtime order:       rate  →  CORS  →  auth  →  routes
# CORS must sit OUTSIDE auth: browser preflights are credentialless by spec, and auth's
# own 401 JSONResponses need ACAO headers too, or the browser can't even READ the 401
# and TokenGate's entry prompt never fires.
app.add_middleware(BaseHTTPMiddleware, dispatch=require_token)

# The desktop app's webview serves the UI from one of the Tauri origins (per platform), so they are allowed by default.
_DEFAULT_CORS_ORIGINS = "http://localhost:3000,http://tauri.localhost,https://tauri.localhost,tauri://localhost"
_CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("AV_CORS_ORIGINS", _DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]
if not _CORS_ORIGINS:
    _CORS_ORIGINS = _DEFAULT_CORS_ORIGINS.split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
    allow_headers=["*"],
    # Lets the web UI on another port send its refresh cookie; never combined with "any origin".
    allow_credentials="*" not in _CORS_ORIGINS,
)


@app.middleware("http")
async def open_pricing_to_every_origin(request: Request, call_next):
    """The price list is public and the website reads it from another origin; no credentials are involved."""
    response = await call_next(request)
    if request.url.path == "/api/pricing":
        response.headers["Access-Control-Allow-Origin"] = "*"
        if "access-control-allow-credentials" in response.headers:
            del response.headers["access-control-allow-credentials"]
    return response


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


@app.middleware("http")
async def limit_request_rate(request: Request, call_next):
    bucket = rate_limit.bucket_class_for(request.url.path)
    if bucket is None:
        return await call_next(request)
    client = request.client.host if request.client else "unknown"
    retry_after = (
        await _REDIS_RATE_LIMITER.check(client, bucket) if _REDIS_RATE_LIMITER is not None
        else _RATE_LIMITER.check(client, bucket)
    )
    if retry_after is not None:
        return JSONResponse(
            status_code=429,
            content={"detail": f"Rate limit exceeded for '{bucket}' operations"},
            headers={"Retry-After": str(retry_after)},
        )
    return await call_next(request)


@app.middleware("http")
async def limit_commit_body(request: Request, call_next):
    """A commit push is parsed whole, so its declared size is capped before the body is read."""
    if request.method == "POST" and request.url.path == "/api/commits":
        declared = request.headers.get("content-length")
        if declared is None:
            return JSONResponse(status_code=411, content={"detail": "Content-Length is required"})
        if not declared.isdigit() or int(declared) > MAX_COMMIT_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": f"commit exceeds AV_MAX_COMMIT_BODY_BYTES ({MAX_COMMIT_BODY_BYTES})"})
    return await call_next(request)


# Registered LAST among the four `http` middlewares, which Starlette applies in REVERSE
# registration order -- deliberately the OUTERMOST layer, so it observes every request
# end to end. Adds no response header and never touches the body -- purely read-only
# bookkeeping around `call_next`.
# The desktop app may stop an idle local registry; its own requests and health probes are not use.
_APP_ORIGINS = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}
_last_other_request = time.monotonic()


@app.middleware("http")
async def collect_metrics(request: Request, call_next):
    global _last_other_request
    start = time.monotonic()
    if request.url.path not in ("/api/health", "/api/ready", "/metrics") and request.headers.get("origin") not in _APP_ORIGINS:
        _last_other_request = start
    response = await call_next(request)
    duration = time.monotonic() - start

    # Starlette's router sets `scope["route"]` DURING route resolution, inside call_next()
    # above. An early rejection (429/401 before routing) never sets it; those land on one
    # constant label (V1.6.3) -- the raw path used to be the fallback, which let a
    # path-scanning client mint one metrics series per probed URL for the process' life.
    route = request.scope.get("route")
    path_template = route.path if route is not None else "unmatched"

    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal is not None else None

    metrics.record_request(request.method, path_template, response.status_code, duration, tenant_id)
    return response


DATA_DIR = Path(os.environ.get("AV_DATA_DIR", "/data"))
storage = CASStorage(DATA_DIR, legacy_fallback=not edition.is_cloud())

# Physical per-tenant CAS object storage separation — OFF by default ("shared": one
# global dedup domain, as always). "isolated" physically separates every tenant's
# objects/trees on disk AND in the Bloom filter, at a real cost: cross-tenant dedup is
# lost entirely (identical bytes held by k tenants stored k times); intra-tenant dedup
# is unaffected. See development/architecture.md's Tenancy Isolation Contract.
CAS_ISOLATION: str = os.environ.get("AV_CAS_ISOLATION", "shared")
if CAS_ISOLATION not in ("shared", "isolated"):
    raise RuntimeError(f"AV_CAS_ISOLATION must be 'shared' or 'isolated', got {CAS_ISOLATION!r}")


def _cas_tenant_id(request: Request) -> str | None:
    """The tenant_id CAS storage/cache/DB-existence-checks should scope to for THIS
    request -- `None` under the default `shared` isolation mode, or the caller's real
    tenant once an operator opts into `AV_CAS_ISOLATION=isolated`."""
    if CAS_ISOLATION != "isolated":
        return None
    return _principal(request).tenant_id or DEFAULT_TENANT_ID

# --- Request size guards for push_commit (reject hostile/oversized payloads early) ---
def _env_cap(name: str, default: int, hard_max: int) -> int:
    """An operator-tunable cap: `name` from the environment, never above `hard_max` (a typo must not disable the guard)
    and never below 1. A non-integer value fails startup loudly."""
    raw = os.environ.get(name, "").strip()
    return default if not raw else max(1, min(int(raw), hard_max))


MAX_TREE_ENTRIES = _env_cap("AV_MAX_TREE_ENTRIES", 100_000, 1_000_000)
MAX_METRICS = _env_cap("AV_MAX_METRICS", 1_000, 10_000)
MAX_TAGS = _env_cap("AV_MAX_TAGS", 200, 1_000)
MAX_MESSAGE_LEN = _env_cap("AV_MAX_MESSAGE_CHARS", 20_000, 200_000)
MAX_TAG_LEN = 200
# Bounds on what a pushed commit may carry; checked before any recursion or database work.
MAX_PATH_LEN = _env_cap("AV_MAX_PATH_LEN", 4096, 32_768)
MAX_PATH_DEPTH = _env_cap("AV_MAX_PATH_DEPTH", 64, 512)
MAX_COMPONENT_LEN = _env_cap("AV_MAX_COMPONENT_LEN", 255, 4096)
MAX_COMMIT_BODY_BYTES = _env_cap("AV_MAX_COMMIT_BODY_BYTES", 128 * 1024 * 1024, 2 * 1024 ** 3)
MAX_PIECES = _env_cap("AV_MAX_PIECES", 200_000, 2_000_000)  # layers or chunks of one file
MAX_JSON_DEPTH = 8
# On by default: the registry recomputes a pushed commit's hash. Off only for diagnostics and the legacy test suite.
VERIFY_COMMIT_HASH = os.environ.get("AV_VERIFY_COMMIT_HASH", "1") != "0"

# Object upload cap in bytes (V1.6.3); 0 = unlimited (the default -- model shards are
# routinely multi-GB). Enforced against Content-Length when present AND while streaming,
# so a chunked body without a length can't bypass it. Uploads already stream to disk in
# 4 MiB pieces (storage.store_object), so this bounds disk, not RAM.
MAX_UPLOAD_BYTES = int(os.environ.get("AV_MAX_UPLOAD_BYTES", "0") or "0")


class _UploadTooLarge(Exception):
    pass


async def _spool_encoded(stream) -> tuple[Any, int]:
    """Writes an avz1 request body to a temporary file (bounded by whatever limiter wraps `stream`) and returns it with
    the raw length its header declares. Decoding from a file keeps memory flat whatever the compression ratio."""
    import tempfile

    spool = tempfile.TemporaryFile(dir=storage.base_path)
    buf = bytearray()
    try:
        async for chunk in stream:
            buf.extend(chunk)
            if len(buf) >= 4 * 1024 * 1024:
                await asyncio.to_thread(spool.write, bytes(buf))
                buf.clear()
        if buf:
            await asyncio.to_thread(spool.write, bytes(buf))
        spool.seek(0)
        try:
            raw_len = objcodec.parse_header(spool.read(objcodec.HEADER_LEN))[2]
        except objcodec.CodecError as exc:
            raise ValueError(str(exc)) from None
        spool.seek(0)
        return spool, raw_len
    except BaseException:
        spool.close()
        raise


async def _decoded_stream(spool, max_raw: int | None):
    """The raw bytes of an avz1 spool, block by block, off the event loop; closes the spool when done."""
    gen = objcodec.iter_decoded(spool, max_raw)
    done = object()
    try:
        while True:
            block = await asyncio.to_thread(next, gen, done)
            if block is done:
                return
            yield block
    except objcodec.CodecError as exc:
        raise ValueError(str(exc)) from None
    finally:
        spool.close()


async def _limited_stream(stream, max_bytes: int):
    """Re-yields `stream`'s chunks, raising `_UploadTooLarge` the moment the running
    total passes `max_bytes` -- the storage layer's `except Exception` cleanup then
    removes the temp file it was writing."""
    seen = 0
    async for chunk in stream:
        seen += len(chunk)
        if seen > max_bytes:
            raise _UploadTooLarge(seen)
        yield chunk


class RefUpdate(BaseModel):
    commit_hash: str
    # Optional/additive: when set, update_ref only advances the ref if its CURRENT
    # commit_hash equals expected_hash -- compare-and-swap instead of last-write-wins.
    expected_hash: Optional[str] = None
    # v1.9.0, additive: "branch" (default) or "tag". A tag is immutable unless `force`;
    # `meta` carries an annotated tag's tagger/time/message.
    kind: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None
    force: bool = False
    # v1.15.0, additive: advance only if the ref does not exist yet; otherwise 409 ref_race.
    create: bool = False


# Ref names end up as filesystem paths in the legacy CASStorage fallback
# (refs_dir / ref_name). Because the route uses {ref_name:path}, a raw value like
# "../../etc/passwd" would otherwise escape the data directory (path traversal / LFI).
# The rule is shared with the CLI (`av_cli.refnames`), so both sides reject the same names.
def validate_ref_name(ref_name: str) -> str:
    try:
        return _validate_ref_name(ref_name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ref name")


# ---------------------------------------------------------------------------
# Merkle Tree builder
# ---------------------------------------------------------------------------

_HEX64 = re.compile(r"^[a-f0-9]{64}$")


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _piece_problem(piece: Any, with_offset: bool) -> str | None:
    if not isinstance(piece, dict) or not isinstance(piece.get("hash"), str) or not _HEX64.match(piece["hash"]):
        return "a layer or chunk without a valid hash"
    if "size" in piece and not _is_count(piece["size"]):
        return "a layer or chunk with an invalid size"
    if "offset" in piece and not _is_count(piece["offset"]):
        return "a layer or chunk with an invalid offset"
    if "name" in piece and (not isinstance(piece["name"], str) or len(piece["name"]) > 1024):
        return "a layer with an invalid name"
    if "blocks" in piece and not (isinstance(piece["blocks"], str) and _HEX64.match(piece["blocks"])):
        return "a layer or chunk with an invalid checksum list"
    return None


def tree_problem(tree: Any) -> str | None:
    """Why a flat `path -> entry` commit tree is refused, or None. Runs before any recursion or
    database work, so malformed input costs one pass and never an exception."""
    if not isinstance(tree, dict):
        return "tree is not an object"
    if len(tree) > MAX_TREE_ENTRIES:
        return "tree has too many entries"
    dirs: set[str] = set()
    for path, info in tree.items():
        why = rel_path_problem(path, windows=False, max_len=MAX_PATH_LEN, max_depth=MAX_PATH_DEPTH,
                               max_component=MAX_COMPONENT_LEN)
        if why:
            return f"path {str(path)[:80]!r}: {why}"
        parts = path.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
        if isinstance(info, str):  # legacy code format: just the hash
            if not _HEX64.match(info):
                return f"entry {path[:80]!r}: invalid hash"
            continue
        if not isinstance(info, dict) or not isinstance(info.get("hash"), str) or not _HEX64.match(info["hash"]):
            return f"entry {path[:80]!r}: missing or invalid hash"
        if "size" in info and not _is_count(info["size"]):
            return f"entry {path[:80]!r}: invalid size"
        if "type" in info and (not isinstance(info["type"], str) or len(info["type"]) > 32):
            return f"entry {path[:80]!r}: invalid type"
        if "blocks" in info and not (isinstance(info["blocks"], str) and _HEX64.match(info["blocks"])):
            return f"entry {path[:80]!r}: invalid blocks"
        for key in ("layers", "chunks"):
            pieces = info.get(key, [])
            if not isinstance(pieces, list) or len(pieces) > MAX_PIECES:
                return f"entry {path[:80]!r}: invalid {key}"
            for piece in pieces:
                why = _piece_problem(piece, key == "chunks")
                if why:
                    return f"entry {path[:80]!r}: {why}"
    clash = dirs.intersection(tree)
    if clash:
        return f"path {sorted(clash)[0][:80]!r} is both a file and a directory"
    return None


def json_problem(value: Any, *, max_depth: int = MAX_JSON_DEPTH, max_nodes: int = 100_000) -> str | None:
    """Refuses JSON nested deeper than `max_depth` or with more than `max_nodes` values (iterative, no recursion)."""
    stack = [(value, 1)]
    seen = 0
    while stack:
        item, depth = stack.pop()
        seen += 1
        if seen > max_nodes:
            return "too many values"
        if depth > max_depth:
            return "nested too deeply"
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return None


def _file_entry(name: str, info: Any) -> Dict[str, Any]:
    # Support both flat-tree format {"hash":..., "size":..., "type":...}
    # and legacy code/artifacts split format (just a plain hash string).
    if isinstance(info, str):
        info = {"hash": info, "size": 0, "type": "code"}
    return {
        "name": name,
        "child_hash": None,
        "obj_hash": info.get("hash"),
        "type": info.get("type", "file"),
        "size": info.get("size", 0),
        "layers": info.get("layers", []),
        "chunks": info.get("chunks", []),
        # Only when present, so the tree hash of an entry without a checksum list is the one it always had.
        **({"blocks": info["blocks"]} if info.get("blocks") else {}),
    }


async def build_merkle_tree(db: AsyncSession, tree_data: Dict[str, Any],
                            cas_tenant_id: str | None = None) -> str:
    """Converts the flat path→info dict (from a commit) into a content-addressed Merkle Tree
    stored in DBTree rows and returns the root tree hash. Iterative, bottom-up: depth costs a
    list, never the interpreter stack. The input must have passed `tree_problem`.
    `cas_tenant_id`: None under `shared` isolation (the existence check stays global);
    under `isolated`, scoped to the caller's tenant so tenant B never skips creating its
    own tree rows just because tenant A has identical content."""
    root: Dict[str, Any] = {}
    for path, info in tree_data.items():
        parts = path.split("/")
        cur = root
        for name in parts[:-1]:
            cur = cur.setdefault(name, {"dir": {}})["dir"]
        cur[parts[-1]] = {"info": info}

    order: List[Dict[str, Any]] = []
    stack: List[tuple] = [(root, False)]
    while stack:
        directory, expanded = stack.pop()
        if expanded:
            order.append(directory)
            continue
        stack.append((directory, True))
        stack.extend((node["dir"], False) for node in directory.values() if "dir" in node)

    hashes: Dict[int, str] = {}
    for directory in order:
        entries = []
        for name, node in sorted(directory.items()):
            if "dir" in node:
                entries.append({"name": name, "child_hash": hashes[id(node["dir"])], "obj_hash": None,
                                "type": "tree", "size": 0})
            else:
                entries.append(_file_entry(name, node["info"]))
        hashes[id(directory)] = await _store_tree(db, entries, cas_tenant_id)
    return hashes[id(root)]


async def _store_tree(db: AsyncSession, entries: List[Dict[str, Any]], cas_tenant_id: str | None) -> str:
    tree_content = json.dumps(entries, sort_keys=True)
    tree_hash = hashlib.sha256(tree_content.encode()).hexdigest()

    tree_exists_stmt = select(DBTree).where(DBTree.tree_hash == tree_hash)
    if cas_tenant_id is not None:
        tree_exists_stmt = tree_exists_stmt.where(DBTree.tenant_id == cas_tenant_id)
    result = await db.execute(tree_exists_stmt.limit(1))
    if not result.first():
        for entry in entries:
            db.add(
                DBTree(
                    tree_hash=tree_hash,
                    path_name=entry["name"],
                    child_tree_hash=entry["child_hash"],
                    object_hash=entry["obj_hash"],
                    type=entry["type"],
                    size=entry["size"],
                    layers=entry.get("layers", []),
                    chunks=entry.get("chunks", []),
                    blocks=entry.get("blocks"),
                )
            )
        await db.flush()

    return tree_hash


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/api/pricing")
async def get_pricing() -> Dict[str, Any]:
    """The public price list, net of VAT, in cents."""
    catalog = pricing.load_catalog()
    return {**catalog, "plans": {name: {**plan, "all_features": pricing.features_of(name, catalog)}
                                 for name, plan in catalog["plans"].items()}}


@app.get("/api/health")
def health_check() -> dict:
    """Liveness: DB-free, auth-exempt, always answers if the process is up at all. Do
    NOT add any dependency check here — VaultClient.server_available() and every CI
    probe key off this staying reachable even when the server is otherwise unhealthy
    (e.g. an unwritable AV_DATA_DIR — see /api/ready for that check)."""
    return {"status": "ok", "version": _installed_version(), "object_encodings": [objcodec.ENCODING],
            "others_idle_seconds": int(time.monotonic() - _last_other_request),
            "driver": {"range_reads": True, "batch_download": True, "workload_tokens": True, "driver_policy": True, "fabric": True}}


@app.get("/api/ready")
async def readiness_check(db: AsyncSession = Depends(get_session)) -> Response:
    """Readiness — DB connectivity, Redis reachability, and AV_DATA_DIR writability.
    Targets the failure mode where /api/health stays green even when AV_DATA_DIR is
    unwritable and every object upload 500s. 200 with `ready: true` when every check
    passes; 503 with per-check detail otherwise -- never raises."""
    checks: dict[str, bool] = {}

    try:
        await db.execute(select(1))
        checks["database"] = True
    except Exception:
        checks["database"] = False

    try:
        # cache.ping() is a raw connectivity probe that does not swallow errors, unlike
        # check_hash_exists() which deliberately fails OPEN for its own optimistic use.
        await cache.ping()
        checks["redis"] = True
    except Exception:
        checks["redis"] = False

    try:
        probe = storage.base_path / f".ready-probe-{os.getpid()}"
        probe.write_text("ok")
        probe.unlink()
        checks["data_dir_writable"] = True
    except Exception:
        checks["data_dir_writable"] = False

    ready = all(checks.values())
    body = json.dumps({"ready": ready, "checks": checks})
    return Response(content=body, media_type="application/json",
                    status_code=200 if ready else 503)


@app.get("/api/metrics", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_metrics(db: AsyncSession = Depends(get_session)) -> Response:
    """Prometheus text-exposition metrics. `admin`-scoped like every other observability
    surface in this file. Per-process counters ONLY -- webhook queue depth and DB pool
    state are live snapshots at scrape time, everything else is a running total."""
    from .database import app_engine, engine

    try:
        queue_depth = (await db.execute(
            select(func.count()).select_from(DBWebhookDelivery)
            .where(DBWebhookDelivery.status.in_(["pending", "failed"]))
        )).scalar_one()
    except Exception:
        queue_depth = None

    pool_stats = {}
    for name, target_engine in (("primary", engine), ("app", app_engine)):
        if name == "app" and target_engine is engine:
            continue  # AV_APP_DATABASE_URL unset -- don't double-report the same engine
        try:
            pool_stats[name] = {"checked_out": target_engine.pool.checkedout()}
        except Exception:
            pass

    from . import sysres as _sysres

    try:
        migration = await migration_routes.stats(db)
    except Exception:
        migration = None

    body = metrics.render_prometheus_text(
        webhook_queue_depth=queue_depth, db_pool_stats=pool_stats,
        process_rss_bytes=_sysres.current_rss_bytes(), process_peak_rss_bytes=_sysres.peak_rss_bytes(),
        migration=migration,
    )
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")


# ---------------------------------------------------------------------------
# Objects (CAS blobs)
# ---------------------------------------------------------------------------

@app.post("/api/objects/{hash}")
async def upload_object(
    hash: str, request: Request, db: AsyncSession = Depends(get_session)
) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")

    cas_tenant_id = _cas_tenant_id(request)

    # Fast path: Bloom Filter check before hitting DB
    might_exist = await cache.check_hash_exists(hash, cas_tenant_id)
    if might_exist:
        stmt = select(DBObject).where(DBObject.hash == hash)
        # Isolated mode ONLY: scope the existence check to the caller's own tenant, so
        # tenant B never sees a 409 for content only tenant A has ever uploaded (the
        # exact data-loss shape WP-21's own design review caught -- see CAS_ISOLATION's
        # module comment). Shared mode (default) deliberately does NOT add this filter:
        # a global existence check across every tenant IS what "shared" means, and
        # every pre-v1.3.3 deployment already depends on that for cross-tenant dedup.
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        if result.scalar_one_or_none():
            return Response(status_code=409, content="Object already exists")

    quota_tenant, limit = await _quota_of(request, db)
    bucket = await own_storage.active(db, quota_tenant)
    if bucket is not None:
        limit = None  # the workspace's own bucket does not count against the plan
    declared = request.headers.get("content-length")
    # Refused before the body is read when it cannot fit; the binding check is the reservation below.
    if limit is not None and declared is not None and declared.isdigit() \
            and await usage.used(db, quota_tenant) + int(declared) > limit:
        raise _storage_full()

    if MAX_UPLOAD_BYTES > 0:
        if declared is not None and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        body = _limited_stream(request.stream(), MAX_UPLOAD_BYTES)
    else:
        body = request.stream()
    encoding = request.headers.get("x-av-object-encoding")
    if encoding:
        if encoding != objcodec.ENCODING:
            raise HTTPException(status_code=415, detail=f"unsupported object encoding: only {objcodec.ENCODING} is accepted")
        try:
            spool, raw_len = await _spool_encoded(body)
        except _UploadTooLarge:
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # The decoded size is what is stored, so the size limits apply to it, before anything is written.
        if (MAX_UPLOAD_BYTES > 0 and raw_len > MAX_UPLOAD_BYTES) or (
                limit is not None and await usage.used(db, quota_tenant) + raw_len > limit):
            spool.close()
            if limit is not None and not (MAX_UPLOAD_BYTES > 0 and raw_len > MAX_UPLOAD_BYTES):
                raise _storage_full()
            raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
        body = _decoded_stream(spool, MAX_UPLOAD_BYTES if MAX_UPLOAD_BYTES > 0 else None)

    try:
        path = await storage.store_object(hash, body, cas_tenant_id)
        size = path.stat().st_size
        if bucket is not None:
            try:
                await own_storage.put_upload(db, bucket, hash, path)
            except backends.BackendError as exc:
                path.unlink(missing_ok=True)  # a leftover would make the next HEAD claim the object exists
                raise HTTPException(status_code=502, detail=f"own storage refused the upload: {exc}")
        # A refused or duplicate upload rolls this back; its file is swept by garbage collection.
        elif not await usage.reserve(db, quota_tenant, size, limit):
            raise _storage_full()
        db.add(DBObject(hash=hash, size=size))
        await db.commit()
        if bucket is not None:
            path.unlink(missing_ok=True)
        elif os.getenv("AV_SERVER_COMPRESS", "").strip().lower() in ("1", "on", "true", "yes"):
            await asyncio.to_thread(objcodec.compress_file, path)  # quota and DB keep the raw size
        await cache.add_hash(hash, cas_tenant_id)
        return Response(status_code=201)
    except HTTPException:
        await db.rollback()
        raise
    except _UploadTooLarge:
        raise HTTPException(status_code=413, detail=f"object exceeds AV_MAX_UPLOAD_BYTES ({MAX_UPLOAD_BYTES})")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        # A concurrent upload of the same hash (same tenant, same hash -- the composite
        # PK is (tenant_id, hash)) inserted the row first. CAS is idempotent (identical
        # content), so treat the duplicate as success rather than a 500.
        await db.rollback()
        await cache.add_hash(hash, cas_tenant_id)
        return Response(status_code=409, content="Object already exists")
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))


class _LargeChunkFileResponse(FileResponse):
    """FileResponse with 1 MB reads: the default 64 KB costs a thread hop per chunk, which dominated a multi-MB download."""

    chunk_size = 1024 * 1024


@app.get("/api/objects/{hash}")
async def download_object(hash: str, request: Request) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    obj_path = storage.get_object_path(hash, _cas_tenant_id(request))
    if not obj_path:
        away = await own_storage.download(_principal(request).tenant_id or DEFAULT_TENANT_ID, hash, request)
        if away is None:
            raise HTTPException(status_code=404, detail="Object not found")
        return away

    # V1.6.0: was a hand-rolled 8MB-chunked StreamingResponse with no Range/ETag/caching
    # support at all -- every partial-fetch/resume had to re-download the whole object, and
    # nothing was ever cacheable. An object's hash IS its content address (immutable by the
    # CAS invariant, never mutated in place), so `ETag: "<hash>"` and a permanent
    # `Cache-Control` are exact, not approximations -- unlike an ETag on mutable content,
    # this one can never go stale. Starlette's FileResponse sets Content-Length, honors
    # `Range` requests (206 Partial Content, via os.stat + sendfile where available), and
    # handles `If-None-Match`/conditional requests against the ETag automatically.
    headers = {"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{hash}"',
               "Vary": "X-AV-Accept-Object-Encoding"}
    wants_encoded = request.headers.get("x-av-accept-object-encoding") == objcodec.ENCODING
    encoded = await asyncio.to_thread(objcodec.is_encoded, obj_path)
    if wants_encoded:
        headers["ETag"] = f'"{hash}-{objcodec.ENCODING}"'
        packed = obj_path if encoded else await asyncio.to_thread(_pack_for_download, obj_path)
        if packed is not None:
            headers["X-AV-Object-Encoding"] = objcodec.ENCODING
            if encoded:
                return _LargeChunkFileResponse(packed, media_type="application/octet-stream", headers=headers)
            return StreamingResponse(_drain(packed), media_type="application/octet-stream", headers=headers)
        headers["ETag"] = f'"{hash}"'
    if encoded:
        size = objcodec.decoded_size(obj_path)
        wanted = _one_range(request.headers.get("range", ""), size)
        if wanted is not None:  # a compressed object is read from the middle too, by its frames
            start, end = wanted
            headers.update({"Content-Range": f"bytes {start}-{end - 1}/{size}", "Content-Length": str(end - start)})
            return StreamingResponse(objcodec.iter_range(obj_path, start, end), status_code=206,
                                     media_type="application/octet-stream", headers=headers)
        headers["Content-Length"] = str(size)
        return StreamingResponse(objcodec.iter_object(obj_path), media_type="application/octet-stream", headers=headers)
    return _LargeChunkFileResponse(obj_path, media_type="application/octet-stream", headers=headers)


def _pack_for_download(path: Path):
    """A raw object's avz1 form in a temporary file, or None when compressing would not pay off."""
    import tempfile

    size = path.stat().st_size
    if size < objcodec.MIN_SIZE:
        return None
    with open(path, "rb") as src:
        stride = objcodec.pick_stride(src.read(objcodec.SAMPLE))
        if stride is None:
            return None
        src.seek(0)
        packed = tempfile.TemporaryFile(dir=storage.base_path)
        if objcodec.encode_stream(src, size, packed, stride) >= size:
            packed.close()
            return None
    packed.seek(0)
    return packed


def _one_range(header: str, size: int) -> tuple[int, int] | None:
    """(start, end) of a single `bytes=a-b` or `bytes=a-` request inside an object of `size` bytes; None otherwise, and the
    whole object is then sent."""
    found = re.match(r"^bytes=(\d+)-(\d*)$", header)
    if found is None:
        return None
    start, last = int(found[1]), int(found[2]) if found[2] else size - 1
    return (start, min(last + 1, size)) if start < size and start <= last else None


def _drain(handle):
    with handle:
        while block := handle.read(1024 * 1024):
            yield block


@app.head("/api/objects/{hash}")
async def head_object(
    hash: str, request: Request, db: AsyncSession = Depends(get_session)
) -> Response:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")

    cas_tenant_id = _cas_tenant_id(request)
    might_exist = await cache.check_hash_exists(hash, cas_tenant_id)
    if might_exist:
        stmt = select(DBObject).where(DBObject.hash == hash)
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        obj = result.scalar_one_or_none()
        if obj:
            return Response(status_code=200, headers={"Content-Length": str(obj.size)})
    else:
        # Bloom says no → quick fallback to filesystem for safety
        size = storage.get_object_size(hash, cas_tenant_id)
        if size is not None:
            return Response(status_code=200, headers={"Content-Length": str(size)})

    return Response(status_code=404)


# ---------------------------------------------------------------------------
# Commits
# ---------------------------------------------------------------------------

def _expected_commit_hash(commit_data: Dict[str, Any]) -> str:
    """The hash the client computed: sha256 of the canonical payload, which excludes the hash and signature
    fields it adds afterwards. The one canonicalization is the CLI's (`signing.canonical_commit_bytes`)."""
    from av_core.signing import canonical_commit_bytes

    payload = {k: v for k, v in commit_data.items() if k not in ("hash", "signature")}
    return hashlib.sha256(canonical_commit_bytes(payload)).hexdigest()


def _commit_payload(commit_data: Dict[str, Any], commit_hash: str) -> Optional[bytes]:
    """The hashed bytes of a commit, compressed; None when they don't reproduce `commit_hash` (nothing to vouch for)."""
    from av_core.signing import canonical_commit_bytes

    data = canonical_commit_bytes({k: v for k, v in commit_data.items() if k not in ("hash", "signature")})
    return zlib.compress(data, 6) if hashlib.sha256(data).hexdigest() == commit_hash else None


def _payload_out(payload: Optional[bytes]) -> Optional[str]:
    return base64.b64encode(payload).decode("ascii") if payload else None


def _commit_conflicts(existing: DBCommit, data: Dict[str, Any], message: str, tags: list, metrics: dict,
                      project_id: str) -> bool:
    """True when a pushed commit shares a stored commit's hash but not its content (the fields the server keeps verbatim)."""
    return (
        message != (existing.message or "")
        or list(data.get("parents") or []) != _full_parents(existing.parent_hash, existing.extra_parents)
        or list(tags) != list(existing.tags or [])
        or metrics != dict(existing.metrics or {})
        or project_id != existing.project_id
    )


@app.post("/api/commits")
async def push_commit(
    request: Request, commit_data: Dict[str, Any], db: AsyncSession = Depends(get_session)
) -> Response:
    commit_hash = commit_data.get("hash", "")
    if not isinstance(commit_hash, str) or not re.match(r"^[a-f0-9]{64}$", commit_hash):
        raise HTTPException(status_code=400, detail="Invalid commit hash format")

    existing = (await db.execute(select(DBCommit).where(DBCommit.hash == commit_hash))).scalar_one_or_none()

    # Reject oversized/abusive payloads before doing any DB work (the endpoint is otherwise
    # unauthenticated; without bounds a single request could store an unbounded tree/metrics
    # blob). These limits are generous for real ML repos but cap pathological input.
    raw_tree = commit_data.get("tree", {})
    if not isinstance(raw_tree, dict) or len(raw_tree) > MAX_TREE_ENTRIES:
        raise HTTPException(status_code=422, detail="Commit tree too large or malformed")
    metrics = commit_data.get("metrics", {})
    if not isinstance(metrics, dict) or len(metrics) > MAX_METRICS:
        raise HTTPException(status_code=422, detail="Too many metrics or malformed")
    if json_problem(metrics):
        raise HTTPException(status_code=422, detail=f"Metrics {json_problem(metrics)}")
    tags = commit_data.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or any(
        not isinstance(t, str) or len(t) > MAX_TAG_LEN for t in tags
    ):
        raise HTTPException(status_code=422, detail="Too many/oversized tags or malformed")
    message = commit_data.get("message", "") or ""
    if not isinstance(message, str) or len(message) > MAX_MESSAGE_LEN:
        raise HTTPException(status_code=422, detail="Commit message too long")
    parents_in = commit_data.get("parents", [])
    if not isinstance(parents_in, list) or len(parents_in) > 1_000 or any(
        not isinstance(p, str) or not _HEX64.match(p) for p in parents_in
    ):
        raise HTTPException(status_code=422, detail="Invalid parents")

    # Fall back to a single "legacy" bucket rather than rejecting the push outright, so
    # an older client that hasn't picked up the project_id backfill still syncs.
    project_id = commit_data.get("project_id") or "legacy"
    project_name = commit_data.get("project_name") or "Legacy / Unknown"
    if not isinstance(project_id, str) or len(project_id) > 128 or not isinstance(project_name, str) or len(project_name) > 200:
        raise HTTPException(status_code=422, detail="Invalid project_id/project_name")

    # Support both new flat-tree and legacy {code:{}, artifacts:{}} formats
    if "code" in raw_tree or "artifacts" in raw_tree:
        # Flatten legacy format into unified dict
        code, artifacts = raw_tree.get("code", {}), raw_tree.get("artifacts", {})
        if not isinstance(code, dict) or not isinstance(artifacts, dict):
            raise HTTPException(status_code=422, detail="Commit tree too large or malformed")
        flat_tree: Dict[str, Any] = {}
        for path, h in code.items():
            flat_tree[path] = {"hash": h, "size": 0, "type": "code"}
        for path, info in artifacts.items():
            flat_tree[path] = info
        raw_tree = flat_tree
    why = tree_problem(raw_tree)
    if why:
        raise HTTPException(status_code=422, detail=f"Invalid commit tree: {why}")

    # The registry recomputes the hash from the payload instead of trusting the claimed one. A restore from an
    # archive (admin only) carries rows the server re-serialised, which cannot reproduce the original bytes.
    restoring = request.headers.get("x-av-restore") == "1" and authz_module.has_scope(
        getattr(request.state, "scopes", None) or ["*"], "admin")
    if VERIFY_COMMIT_HASH and os.environ.get("AV_VERIFY_COMMIT_HASH", "1") != "0" and not restoring:
        expected = _expected_commit_hash(commit_data)
        if expected != commit_hash:
            raise HTTPException(status_code=422, detail={"error": "commit_hash_mismatch", "expected": expected})

    if existing is not None:
        if not restoring and _commit_conflicts(existing, commit_data, message, tags, metrics, project_id):
            return JSONResponse(status_code=409, content={"error": "commit_conflict", "hash": commit_hash})
        return Response(status_code=409, content="Commit already exists")
    if await trash.project_is_trashed(db, project_id):
        raise trash.refuse(project_id)

    # Persist the author-supplied commit time rather than the insert time, otherwise
    # commits flushed late from the client's pending-push queue would sort as "newest"
    # in the dashboard despite being authored earlier. Fall back to now() if absent/invalid.
    commit_ts = None
    raw_ts = commit_data.get("timestamp")
    if raw_ts:
        try:
            parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            # Store naive UTC to stay consistent with the model's utcnow() default column.
            commit_ts = parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
        except (ValueError, TypeError):
            commit_ts = None

    try:
        root_tree_hash = await build_merkle_tree(db, raw_tree, _cas_tenant_id(request))
        parents: List[str] = commit_data.get("parents", [])
        # Merge commits carry parents[1:] in extra_parents (JSON string); parent_hash
        # stays parents[0] for backward compatibility with single-parent-only consumers.
        extra_parents = json.dumps(parents[1:]) if len(parents) > 1 else None
        # An authenticated user pushing with the default "anonymous" author gets their
        # username stamped; explicit client-set authors (AV_AUTHOR) are respected.
        author = commit_data.get("author", "anonymous")
        username = getattr(request.state, "username", None)
        if author == "anonymous" and username:
            author = username
        new_commit = DBCommit(
            hash=commit_hash,
            message=commit_data.get("message", ""),
            author=author,
            parent_hash=parents[0] if parents else None,
            extra_parents=extra_parents,
            root_tree_hash=root_tree_hash,
            payload=_commit_payload(commit_data, commit_hash),
            tags=tags,
            metrics=metrics,
            project_id=project_id,
            project_name=project_name,
        )
        # The client's signature blob rides along verbatim so `av verify` keeps working
        # on cloned/pulled copies, not just in the authoring repo.
        raw_signature = commit_data.get("signature")
        if isinstance(raw_signature, dict):
            new_commit.signature = json.dumps(raw_signature, sort_keys=True)
        env_id = commit_data.get("env_snapshot_id")
        if isinstance(env_id, str) and re.match(r"^[a-f0-9]{64}$", env_id):
            new_commit.env_snapshot_id = env_id
        if commit_ts is not None:
            new_commit.timestamp = commit_ts
        db.add(new_commit)
        await db.flush()

        # --- v1.2.0: run linkage + event + audit -------------------------------
        run_id = commit_data.get("run_id")
        if run_id:
            run_row = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
            if not run_row:
                # Lazy-create: a run the server hasn't seen yet (client registered
                # offline) is created in 'created' state and linked immediately.
                run_row = DBRun(
                    id=run_id, project_id=project_id,
                    created_by=username or author,
                    metrics_summary=dict(metrics) if isinstance(metrics, dict) else {},
                    created_at=utcnow_naive(),
                )
                db.add(run_row)
            else:
                if isinstance(metrics, dict) and metrics:
                    merged = dict(run_row.metrics_summary or {})
                    merged.update(metrics)
                    run_row.metrics_summary = merged
                run_row.updated_at = utcnow_naive()
            # A commit carrying env_snapshot_id back-fills the linked run's pointer when
            # the run doesn't have one yet (first-link wins).
            env_snapshot_id = commit_data.get("env_snapshot_id")
            if env_snapshot_id and not run_row.env_snapshot_id:
                run_row.env_snapshot_id = str(env_snapshot_id)
            db.add(DBRunCommit(run_id=run_id, commit_hash=commit_hash))

        await _emit_event(db, project_id, "commit", {
            "hash": commit_hash,
            "message": new_commit.message,
            "author": author,
            "run_id": run_id,
        })
        await _detect_commit_anomalies(db, project_id, commit_hash, metrics,
                                       parents[0] if parents else None, root_tree_hash)
        await alerts.on_commit(db, new_commit.tenant_id, project_id, commit_hash, metrics,
                               parents[0] if parents else None)
        _audit(db, username, "commit.push", project_id,
               {"hash": commit_hash, "message": new_commit.message}, status_code=201)

        await db.commit()
        return Response(status_code=201)
    except IntegrityError as exc:
        await db.rollback()
        # An IntegrityError here is NOT necessarily "this commit hash already exists" --
        # it can equally be a FK violation on an object the client hasn't uploaded yet.
        # Blindly mapping every IntegrityError to 409 (idempotent-success to the client)
        # would silently drop a commit that never actually landed. Re-check what actually
        # happened before deciding the response.
        recheck = await db.execute(select(DBCommit).where(DBCommit.hash == commit_hash))
        if recheck.scalar_one_or_none():  # pragma: no cover - needs two concurrent inserts of the same commit hash
            return Response(status_code=409, content="Commit already exists")
        raise HTTPException(
            status_code=500,
            detail=(
                "Commit references an object or tree that violates a database constraint "
                f"(commit not stored — are all objects uploaded first?): {exc}"
            ),
        )
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))


async def resolve_trees(db: AsyncSession, root_hashes: list) -> dict:
    """Multi-root form of tree resolution -- one batched, per-depth-level query ACROSS all
    roots at once, instead of a completely separate independent BFS per root. `resolve_tree`
    below is the single-root convenience wrapper; this is the one real implementation both
    it and `list_commits`'s `include_layers=true` share.

    V1.6.0 (WS5.7): `list_commits(include_layers=true)` used to call the single-root
    resolver once per commit on the page (up to `limit` -- default 50 -- fully independent
    tree walks, each paying its own per-depth round trips), even though sibling commits on
    the same branch overwhelmingly share large, unchanged interior subtrees by construction
    (that's the whole point of a Merkle tree). This resolves every root on the page in one
    shared traversal: a tree_hash reachable from more than one root is fetched from the DB
    exactly once per depth level, attributed back to every root it's actually reachable
    from, not re-fetched per root.

    Returns `{root_hash: tree_data}` for every hash in `root_hashes` (an empty dict for a
    falsy/duplicate/unresolvable entry).
    """
    results: dict = {rh: {} for rh in root_hashes}
    # (root_id, tree_hash, path_prefix) -- root_id lets one shared BFS attribute each leaf
    # back to every root that reaches it.
    frontier: list = [(rh, rh, "") for rh in dict.fromkeys(root_hashes) if rh]
    while frontier:
        hashes_needed = {th for _, th, _ in frontier}
        rows = (
            await db.execute(select(DBTree).where(DBTree.tree_hash.in_(list(hashes_needed))))
        ).scalars().all()
        rows_by_hash: Dict[str, list] = {}
        for r in rows:
            rows_by_hash.setdefault(r.tree_hash, []).append(r)

        next_frontier: list = []
        for root_id, th, prefix in frontier:
            for entry in rows_by_hash.get(th, []):
                full_path = f"{prefix}/{entry.path_name}" if prefix else entry.path_name
                if entry.child_tree_hash:
                    next_frontier.append((root_id, entry.child_tree_hash, full_path))
                else:
                    results[root_id][full_path] = {
                        "hash": entry.object_hash,
                        "size": entry.size,
                        "type": entry.type,
                        "layers": entry.layers or [],
                        "chunks": getattr(entry, "chunks", None) or [],
                        **({"blocks": entry.blocks} if getattr(entry, "blocks", None) else {}),
                    }
        frontier = next_frontier
    return results


async def resolve_tree(db: AsyncSession, root_hash: str) -> dict:
    """Single-root convenience wrapper around `resolve_trees` -- see that function's
    docstring for the real (level-order, batched-per-depth) implementation both share."""
    if not root_hash:
        return {}
    return (await resolve_trees(db, [root_hash])).get(root_hash, {})


# V1.6.0 (WS5.5): every push's anomaly detector resolves BOTH the parent commit's tree and
# the new commit's tree -- and on a normal sequential push history, "the parent's tree" is
# almost always the exact same root_tree_hash that WAS "the new tree" one push ago. A
# per-process, bounded LRU means that common case only ever resolves each tree once,
# regardless of how many times it's looked up across a session of pushes. Content-addressed
# by construction (a given root_tree_hash always resolves to the exact same dict, forever),
# so there is no staleness case to invalidate against -- unlike the Bloom Filter's fail-open
# caching, this is an exact cache, not an approximation. Keyed by hash alone (not per-tenant)
# since DBTree rows themselves are never tenant-scoped even under AV_CAS_ISOLATION=isolated.
_TREE_CACHE_MAX = 256
_tree_cache: "collections.OrderedDict[str, dict]" = collections.OrderedDict()


async def _resolve_tree_cached(db: AsyncSession, root_hash: str) -> dict:
    cached = _tree_cache.get(root_hash)
    if cached is not None:
        _tree_cache.move_to_end(root_hash)
        return cached
    tree = await resolve_tree(db, root_hash)
    _tree_cache[root_hash] = tree
    _tree_cache.move_to_end(root_hash)
    while len(_tree_cache) > _TREE_CACHE_MAX:
        _tree_cache.popitem(last=False)
    return tree


def _full_parents(parent_hash: Optional[str], extra_parents_json: Optional[str]) -> List[str]:
    """Reconstructs a commit's complete parents list from the DB columns.

    parent_hash holds parents[0]; merge commits store the rest in extra_parents as a JSON
    array string. Tolerates corrupt/absent JSON (returns just the primary parent) so one
    bad row can't 500 the whole dashboard.
    """
    parents = [parent_hash] if parent_hash else []
    if extra_parents_json:
        try:
            extras = json.loads(extra_parents_json)
            if isinstance(extras, list):
                parents.extend(extras)
        except (ValueError, TypeError):
            pass
    return parents


def _signature_out(raw: Optional[str]) -> Optional[dict]:
    """Decodes a stored signature blob for API responses; corrupt JSON degrades to None
    so one bad row can't 500 commit reads."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (ValueError, TypeError):
        return None


@app.get("/api/commits/{hash}")
async def get_commit(
    hash: str, db: AsyncSession = Depends(get_session)
) -> dict:
    if not re.match(r"^[a-f0-9]{64}$", hash):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    result = await db.execute(select(DBCommit).where(DBCommit.hash == hash))
    commit = result.scalar_one_or_none()
    if not commit:
        # Fallback: try local CAS file storage (backward compat)
        local = storage.get_commit(hash)
        if local:
            return local
        raise HTTPException(status_code=404, detail="Commit not found")

    tree_data = await resolve_tree(db, commit.root_tree_hash) if commit.root_tree_hash else {}

    return {
        "hash": commit.hash,
        "message": commit.message,
        "author": commit.author,
        "timestamp": commit.timestamp.isoformat() if commit.timestamp else None,
        "parent_hash": commit.parent_hash,
        "parents": _full_parents(commit.parent_hash, commit.extra_parents),
        "root_tree_hash": commit.root_tree_hash,
        "payload": _payload_out(commit.payload),
        "tags": commit.tags or [],
        "metrics": commit.metrics or {},
        "tree": tree_data,
        "project_id": commit.project_id,
        "project_name": commit.project_name,
        "signature": _signature_out(commit.signature),
        "env_snapshot_id": commit.env_snapshot_id,
    }


@app.get("/api/commits/{base_hash}/diff/{target_hash}")
async def get_commit_diff(
    base_hash: str, target_hash: str, db: AsyncSession = Depends(get_session)
) -> dict:
    """The semantic diff between any two commits, server-side. Feeds the WebUI's
    arbitrary two-commit weight-diff compare, via the same `_summarize_tree_diff()` the
    run-summary endpoint uses -- one implementation, two call sites."""
    for h in (base_hash, target_hash):
        if not re.match(r"^[a-f0-9]{64}$", h):
            raise HTTPException(status_code=400, detail="Invalid hash format")

    async def _tree_of(h: str) -> dict:
        result = await db.execute(select(DBCommit).where(DBCommit.hash == h))
        commit = result.scalar_one_or_none()
        if not commit:
            raise HTTPException(status_code=404, detail=f"Commit not found: {h}")
        return await resolve_tree(db, commit.root_tree_hash) if commit.root_tree_hash else {}

    old_tree = await _tree_of(base_hash)
    new_tree = await _tree_of(target_hash)
    summary = _summarize_tree_diff(old_tree, new_tree)
    summary["base"] = base_hash
    summary["target"] = target_hash
    return summary


# ---------------------------------------------------------------------------
# Refs
# ---------------------------------------------------------------------------

@app.put("/api/refs/{ref_name:path}")
async def update_ref(
    ref_name: str, payload: RefUpdate, request: Request,
    db: AsyncSession = Depends(get_session),
) -> dict:
    ref_name = validate_ref_name(ref_name)
    project_id = ref_name.split("/", 1)[0] if "/" in ref_name else None
    kind = payload.kind or "branch"
    if kind not in ("branch", "tag"):
        raise HTTPException(status_code=422, detail="kind must be 'branch' or 'tag'")
    if kind == "tag" and ref_name.split("/")[1:2] != ["tags"]:
        raise HTTPException(status_code=422, detail="tag refs are named <project_id>/tags/<name>")
    # SELECT ... FOR UPDATE serializes concurrent writers on this ref row; the
    # expected_hash check below is what makes that serialization meaningful.
    stmt = select(DBRef).where(DBRef.name == ref_name).with_for_update()
    result = await db.execute(stmt)
    ref = result.scalar_one_or_none()
    current_hash = ref.commit_hash if ref else None
    if (ref is not None and ref.deleted_at is not None) or await trash.project_is_trashed(db, project_id):
        raise trash.refuse(ref_name)
    if ref is not None and (ref.kind or "branch") != kind:
        raise HTTPException(status_code=409, detail={"error": "kind_conflict", "ref": ref_name,
                                                     "existing_kind": ref.kind or "branch"})
    if kind == "tag" and ref is not None and current_hash != payload.commit_hash and not payload.force:
        _audit(db, _identity(request), "ref.update", project_id,
               {"ref": ref_name, "commit_hash": payload.commit_hash, "current_hash": current_hash,
                "reason": "tag_exists"}, status_code=409)
        await db.commit()
        raise HTTPException(status_code=409, detail={"error": "tag_exists", "ref": ref_name,
                                                     "current": current_hash})
    if (payload.create and ref is not None) or (payload.expected_hash is not None and current_hash != payload.expected_hash):
        _audit(db, _identity(request), "ref.update", project_id,
               {"ref": ref_name, "commit_hash": payload.commit_hash,
                "expected_hash": payload.expected_hash, "current_hash": current_hash},
               status_code=409)
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail={"error": "ref_race", "ref": ref_name, "current": current_hash,
                    "expected": payload.expected_hash},
        )
    if kind == "tag" and ref is not None and project_id and current_hash != payload.commit_hash:
        await holds.refuse_if_held(db, ref.tenant_id, project_id, "tag.move", _identity(request) or "anonymous")
    if kind == "branch" and project_id:
        reason = await org_rules.refused_ref_update(db, _principal(request).tenant_id or DEFAULT_TENANT_ID,
                                                    ref_name.split("/", 1)[1], payload.commit_hash, current_hash)
        if reason:
            _audit(db, _identity(request), "ref.update", project_id,
                   {"ref": ref_name, "commit_hash": payload.commit_hash, "reason": reason}, status_code=403)
            await db.commit()
            raise HTTPException(status_code=403, detail={"error": "policy_denied", "reason": reason})
    if ref:
        ref.commit_hash = payload.commit_hash
        if kind == "tag":
            ref.meta = payload.meta
    else:
        db.add(DBRef(name=ref_name, commit_hash=payload.commit_hash, kind=kind,
                     meta=payload.meta if kind == "tag" else None))
    await _emit_event(db, project_id, "ref", {"ref": ref_name, "commit_hash": payload.commit_hash, "kind": kind})
    _audit(db, _identity(request), "ref.update", project_id,
           {"ref": ref_name, "commit_hash": payload.commit_hash, "kind": kind}, status_code=200)
    await db.commit()
    return {"status": "updated"}


@app.get("/api/refs/{ref_name:path}")
async def get_ref(
    ref_name: str, db: AsyncSession = Depends(get_session)
) -> dict:
    ref_name = validate_ref_name(ref_name)
    result = await db.execute(select(DBRef).where(DBRef.name == ref_name))
    ref = result.scalar_one_or_none()
    if ref is not None and ref.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Ref not found")
    if not ref:
        # Fallback to legacy file-based storage
        commit_hash = storage.get_ref(ref_name)
        if commit_hash:
            return {"ref": ref_name, "commit_hash": commit_hash}
        raise HTTPException(status_code=404, detail="Ref not found")
    return {"ref": ref.name, "commit_hash": ref.commit_hash, "kind": ref.kind or "branch", "meta": ref.meta}


@app.delete("/api/refs/{ref_name:path}", dependencies=[Depends(require_scope("policy:write"))])
async def delete_ref(ref_name: str, request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    """Deletes a TAG ref. Branches are never deleted here: their history is the registry's record."""
    ref_name = validate_ref_name(ref_name)
    project_id = ref_name.split("/", 1)[0] if "/" in ref_name else None
    ref = (await db.execute(select(DBRef).where(DBRef.name == ref_name).with_for_update())).scalar_one_or_none()
    if ref is None:
        raise HTTPException(status_code=404, detail="Ref not found")
    if (ref.kind or "branch") != "tag":
        raise HTTPException(status_code=422, detail="only tag refs can be deleted")
    await holds.refuse_if_held(db, ref.tenant_id, project_id, "ref.delete", _identity(request) or "anonymous")
    await db.delete(ref)
    await _emit_event(db, project_id, "ref", {"ref": ref_name, "deleted": True, "kind": "tag"})
    _audit(db, _identity(request), "ref.delete", project_id, {"ref": ref_name, "commit_hash": ref.commit_hash}, status_code=200)
    await db.commit()
    return {"status": "deleted"}


@app.get("/api/refs")
async def list_refs(project_id: Optional[str] = None, kind: str = Query("branch", pattern="^(branch|tag|all)$"),
                    limit: int = Query(1000, ge=1, le=5000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)) -> dict:
    # Refs are namespaced "<project_id>/<branch>" by the client rather than via a DB
    # column, since the ref-name path parameter already supports slashes.
    # V1.6.3: bounded (default 1000, ordered by name) -- the dashboard polls this every
    # 15 s and it used to return the whole table. The flat {name: hash} shape is
    # unchanged; a registry with more refs than `limit` pages with `offset`, or uses
    # /api/sync/refs which already carries a paging envelope.
    # `kind` defaults to "branch" so tags never show up where callers expect branches; tag
    # listings (kind=tag) return {name: commit_hash} too, with annotations via GET /api/refs/{name}.
    query = select(DBRef).where(DBRef.deleted_at.is_(None))
    if kind != "all":
        query = query.where(DBRef.kind == kind)
    if project_id:
        query = query.where(DBRef.name.like(f"{project_id}/%"))
    query = query.order_by(DBRef.name).limit(limit).offset(offset)
    result = await db.execute(query)
    refs = result.scalars().all()
    if refs:
        return {r.name: r.commit_hash for r in refs}
    if project_id or offset or kind == "tag":
        return {}
    # Fallback to legacy storage
    legacy = storage.list_refs()
    return dict(sorted(legacy.items())[offset:offset + limit])


# ---------------------------------------------------------------------------
# Stats (legacy endpoint preserved)
# ---------------------------------------------------------------------------

@app.get("/api/stats")
async def get_stats(db: AsyncSession = Depends(get_session)) -> dict:
    # Use indexed DB aggregates instead of walking the CAS objects directory (the Web UI
    # polls this every ~15s); fall back to the filesystem only when the DB has no objects yet.
    total_objects = (await db.execute(select(func.count(DBObject.hash)))).scalar_one()
    if total_objects == 0:
        return storage.get_storage_stats()

    total_size = (await db.execute(select(func.sum(DBObject.size)))).scalar_one() or 0
    total_commits = (await db.execute(select(func.count(DBCommit.hash)))).scalar_one()
    total_refs = (await db.execute(select(func.count(DBRef.name)))).scalar_one()
    return {
        "total_objects": total_objects,
        "total_commits": total_commits,
        "total_refs": total_refs,
        "total_size_bytes": total_size,
    }


# ---------------------------------------------------------------------------
# Garbage Collection
# ---------------------------------------------------------------------------

# Objects newer than this many seconds are never collected, even if no commit references
# them yet -- a client uploads shards before pushing the commit, so GC running inside
# that window would otherwise delete a live, in-flight object. Closes the race without a
# global GC/upload lock.
GC_GRACE_SECONDS = int(os.environ.get("AV_GC_GRACE_SECONDS", "3600"))

# Delete in batches to stay well under driver bind-parameter limits (asyncpg ~32k).


@app.post("/api/admin/gc", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def run_garbage_collection(request: Request, db: AsyncSession = Depends(get_system_session)) -> dict:
    """
    Mark-and-sweep GC (see `gc_run.py`):
    1. Walk every commit's Merkle Tree to collect live hashes.
    2. Delete orphaned DBObject rows and physical shard files (respecting a grace period
       so concurrently-uploaded-but-not-yet-committed objects are not reaped).
    3. Delete DBTree rows for trees no longer referenced.
    4. Rebuild the Redis Bloom Filter from surviving hashes.
    """
    try:
        result = await gc_run.run_gc(db, storage, cache, grace_seconds=GC_GRACE_SECONDS, isolation=CAS_ISOLATION,
                                     event_days=EVENT_RETENTION_DAYS, audit_days=AUDIT_RETENTION_DAYS)
        summary = {key: result[key] for key in ("deleted_objects", "alive_objects", "reused_trees")}
        await _emit_event(db, None, "gc", summary)
        # v1.2.5: GC is destructive (permanently deletes objects/trees) and was the most
        # notable audit-coverage gap — closing it per the WP-2 coverage matrix.
        _audit(db, _identity(request), "admin.gc", None, summary, status_code=200)
        await db.commit()
        return result
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))

@app.get("/api/sync/refs")
async def sync_refs(limit: int = Query(1000, ge=1, le=5000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)):
    """Endpoint for remote teams to pull branch references with pagination."""
    result = await db.execute(select(DBRef).where(DBRef.deleted_at.is_(None))
                              .order_by(DBRef.name).limit(limit).offset(offset))
    refs = result.scalars().all()
    return {
        "timestamp": utcnow_naive().isoformat(),
        # Branches only under `refs` (the shape every client expects); tags ride beside it.
        "refs": {r.name: r.commit_hash for r in refs if (r.kind or "branch") == "branch"},
        "tags": {r.name: {"commit_hash": r.commit_hash, "meta": r.meta} for r in refs if r.kind == "tag"},
        "next_offset": offset + limit if len(refs) == limit else None
    }

BATCH_DOWNLOAD_MAX_OBJECTS = 512


@app.post("/api/sync/batch-download")
async def download_objects_batch(hashes: List[str], request: Request) -> StreamingResponse:
    """Many objects in one response: for each requested hash that exists, a frame of the 64-hex hash, an 8-byte
    big-endian length and the bytes. Hashes the server lacks are simply absent; the client asks again, one by one."""
    if len(hashes) > BATCH_DOWNLOAD_MAX_OBJECTS:
        raise HTTPException(status_code=400, detail=f"at most {BATCH_DOWNLOAD_MAX_OBJECTS} objects per request")
    if not all(re.fullmatch(r"[a-f0-9]{64}", h) for h in hashes):
        raise HTTPException(status_code=400, detail="Invalid hash format")
    tenant = _cas_tenant_id(request)
    paths = [(h, storage.get_object_path(h, tenant)) for h in dict.fromkeys(hashes)]
    away = await own_storage.find_many(_principal(request).tenant_id or DEFAULT_TENANT_ID,
                                       [h for h, path in paths if not path])

    def frames():
        for h, path in paths:
            if not path:
                if h in away:
                    client, size = away[h]
                    yield h.encode("ascii") + size.to_bytes(8, "big")
                    yield from client.open(h)
                continue
            yield h.encode("ascii") + storage.raw_size(path).to_bytes(8, "big")
            yield from objcodec.iter_object(path)

    return StreamingResponse(frames(), media_type="application/x-av-object-stream")


@app.post("/api/sync/batch-objects")
async def check_objects_batch(hashes: List[str], request: Request, db: AsyncSession = Depends(get_session)):
    """Check existence of multiple objects at once for faster synchronization."""
    found = []
    definitely_missing = []
    might_exist = []
    cas_tenant_id = _cas_tenant_id(request)

    # V1.6.0 (Probleme.md): was one awaited BF.EXISTS round trip PER hash -- a real push's
    # object list paid that serially before ever reaching Postgres. check_hashes_exist()
    # batches via BF.MEXISTS (chunked internally), same fail-open semantics per hash.
    existence = await cache.check_hashes_exist(hashes, cas_tenant_id)
    for h in hashes:
        if existence.get(h, True):
            might_exist.append(h)
        else:
            definitely_missing.append(h)

    if might_exist:
        stmt = select(DBObject.hash).where(DBObject.hash.in_(might_exist))
        # Same shared-vs-isolated distinction as upload_object/head_object above --
        # shared mode's global batch existence check is deliberately unfiltered.
        if cas_tenant_id is not None:
            stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
        result = await db.execute(stmt)
        db_found = list(result.scalars().all())
    else:
        db_found = []
        
    for h in db_found:
        found.append(h)
        
    db_found_set = set(db_found)
    actually_missing = definitely_missing + [h for h in might_exist if h not in db_found_set]
    
    return {
        "found": found,
        "missing": actually_missing
    }


# ---------------------------------------------------------------------------
# Web UI Dashboard Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/commits")
async def list_commits(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    project_id: Optional[str] = None,
    include_layers: bool = False,
    db: AsyncSession = Depends(get_session)
) -> dict:
    """Paginated commit list for the Web UI dashboard, newest first. Optionally scoped to
    a single project via ?project_id=. When TENANCY_ENFORCE is on, filtered explicitly to
    the caller's tenant here -- NOT left to RLS alone, since this repo's own default
    docker-compose.yml connects as a Postgres superuser, which unconditionally bypasses
    row-level security (verified live, not assumed).

    ?include_layers=true additionally resolves each returned commit's full tree in this
    single response, replacing WeightDiffPanel.tsx's old N-parallel-requests pattern.
    Trees are resolved sequentially (NOT via asyncio.gather) since get_session() hands
    out one AsyncSession per request backed by a single connection, and concurrent
    queries on it aren't safe.
    """
    query = select(DBCommit).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    count_query = select(func.count(DBCommit.hash)).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    if project_id:
        query = query.where(DBCommit.project_id == project_id)
        count_query = count_query.where(DBCommit.project_id == project_id)
    if TENANCY_ENFORCE:
        caller_tenant = _principal(request).tenant_id
        if caller_tenant is not None:
            query = query.where(DBCommit.tenant_id == caller_tenant)
            count_query = count_query.where(DBCommit.tenant_id == caller_tenant)

    result = await db.execute(query.order_by(DBCommit.timestamp.desc()).limit(limit).offset(offset))
    commits = result.scalars().all()
    total_result = await db.execute(count_query)
    total = total_result.scalar_one()

    commit_dicts = []
    for c in commits:
        d = {
            "hash": c.hash,
            "message": c.message,
            "author": c.author,
            "timestamp": c.timestamp.isoformat() if c.timestamp else None,
            "parent_hash": c.parent_hash,
            "parents": _full_parents(c.parent_hash, c.extra_parents),
            "root_tree_hash": c.root_tree_hash,
            "tags": c.tags or [],
            "metrics": c.metrics or {},
            "project_id": c.project_id,
            "project_name": c.project_name,
            "signature": _signature_out(c.signature),
            "env_snapshot_id": c.env_snapshot_id,
        }
        commit_dicts.append(d)

    if include_layers:
        # V1.6.0 (WS5.7): one shared multi-root resolution for the whole page instead of
        # one independent tree walk per commit -- see resolve_trees()'s own docstring.
        roots = [c.root_tree_hash for c in commits if c.root_tree_hash]
        trees_by_root = await resolve_trees(db, roots) if roots else {}
        for d, c in zip(commit_dicts, commits):
            d["tree"] = trees_by_root.get(c.root_tree_hash, {}) if c.root_tree_hash else {}
            d["payload"] = _payload_out(c.payload)

    return {
        "commits": commit_dicts,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if offset + limit < total else None,
    }


@app.get("/api/projects")
async def list_projects(request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    """Every project that has ever pushed a commit to this registry, for the Web UI's
    Projects tab. A full-table enumeration with no single `project_id`, so
    `_enforce_project_tenant` treats it as a legitimate no-op -- needs its own explicit
    tenant filter below.

    **NOT covered by RLS alone in this repo's own default deployment** -- verified live:
    Postgres unconditionally exempts SUPERUSERS from row-level security, and this repo's
    default `docker-compose.yml` connects as one. RLS still has real value as defense-in-
    depth for a deployment connecting as a genuinely non-superuser role. Some other
    unfiltered list routes (`GET /api/runs`, `GET /api/events`) are not yet fixed the same
    way -- a genuine fix (a dedicated non-superuser role) is an infrastructure change."""
    stmt = (
        select(
            DBCommit.project_id,
            DBCommit.project_name,
            func.count(DBCommit.hash).label("commit_count"),
            func.max(DBCommit.timestamp).label("last_push"),
        ).group_by(DBCommit.project_id, DBCommit.project_name)
        .order_by(func.max(DBCommit.timestamp).desc())
    ).where(DBCommit.project_id.not_in(trash.trashed_projects()))
    if TENANCY_ENFORCE:
        principal = _principal(request)
        if principal.tenant_id is not None:
            stmt = stmt.where(DBCommit.tenant_id == principal.tenant_id)
    caller = _principal(request)
    if caller.project_restricted:
        stmt = stmt.where(DBCommit.project_id.in_(sorted(caller.project_grants)))
    result = await db.execute(stmt)
    return {
        "projects": [
            {
                "project_id": row.project_id,
                "project_name": row.project_name,
                "commit_count": row.commit_count,
                "last_push": row.last_push.isoformat() if row.last_push else None,
            }
            for row in result.all()
        ]
    }


@app.get("/api/dashboard/summary")
async def dashboard_summary(db: AsyncSession = Depends(get_session)) -> dict:
    """Unified summary endpoint for the Web UI dashboard home page."""
    # Commits
    commit_result = await db.execute(
        select(DBCommit).order_by(DBCommit.timestamp.desc()).limit(50)
    )
    commits = commit_result.scalars().all()

    total_commits_result = await db.execute(select(func.count(DBCommit.hash)))
    total_commits = total_commits_result.scalar_one()

    # Refs
    ref_result = await db.execute(select(DBRef).where(DBRef.deleted_at.is_(None)).order_by(DBRef.name).limit(1000))
    refs = ref_result.scalars().all()

    # Objects count and size
    total_objects_result = await db.execute(select(func.count(DBObject.hash)))
    total_objects = total_objects_result.scalar_one()
    
    total_size_result = await db.execute(select(func.sum(DBObject.size)))
    total_size = total_size_result.scalar_one() or 0

    return {
        "server_version": "1.4.0",
        "total_commits": total_commits,
        "total_branches": len(refs),
        "total_objects": total_objects,
        "total_size_bytes": total_size,
        "refs": {r.name: r.commit_hash for r in refs},
        "recent_commits": [
            {
                "hash": c.hash,
                "message": c.message,
                "author": c.author,
                "timestamp": c.timestamp.isoformat() if c.timestamp else None,
                "parent_hash": c.parent_hash,
                "root_tree_hash": c.root_tree_hash,
                "tags": c.tags or [],
                "metrics": c.metrics or {},
            }
            for c in commits[:20]
        ],
    }


# ---------------------------------------------------------------------------
# Autonomous-loop surface (v1.2.0): runs, event stream, webhooks, audit
# ---------------------------------------------------------------------------
# Design notes:
# * Events are an append-only feed whose autoincrement id IS the resumable cursor
#   (?since=<id> returns strictly newer rows, ascending). Orchestrators long-poll with
#   wait=<secs> instead of hot-looping.
# * Webhooks are signed HMAC-SHA256 over the raw JSON body; the signing secret lives in
#   this database by necessity (deliveries must be signed) and is never returned.
# * Runs are first-class (see models.DBRun); commits link to runs at push time via the
#   payload's optional run_id, lazily creating unknown runs so multi-agent pushes never
#   fail on ordering.

import hmac as hmac_mod  # noqa: E402

EVENT_RETENTION_DAYS = int(os.environ.get("AV_EVENT_RETENTION_DAYS", "30"))
_WEBHOOK_TIMEOUT_SECS = 10

# --- RSI R6: server-side anomaly detectors ------------
#
# Each detector emits its own `kind="anomaly"` event (payload carries a `"type"`
# discriminator) ALONGSIDE whatever event the mutation already emits -- a dedicated,
# low-noise feed a monitoring webhook can subscribe to by kind alone. No new delivery
# path: anomalies ride the exact same `_emit_event()` mechanism as `commit`/`run` events.
AV_ANOMALY_METRIC_JUMP_RATIO = float(os.environ.get("AV_ANOMALY_METRIC_JUMP_RATIO", "3.0"))
AV_ANOMALY_MASS_REWRITE_FILES = int(os.environ.get("AV_ANOMALY_MASS_REWRITE_FILES", "200"))
AV_ANOMALY_AUTH_SPIKE_THRESHOLD = int(os.environ.get("AV_ANOMALY_AUTH_SPIKE_THRESHOLD", "5"))
AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS = float(os.environ.get("AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS", "60"))

# In-process sliding window of recent auth failures, keyed by client identifier.
# Intentionally NOT Redis-backed by default: a single-process best-effort signal, not a
# durable security record -- the audit log is already that. Resets after tripping so one
# burst raises exactly one anomaly, not one per subsequent failure.
_AUTH_FAILURE_WINDOW: dict[str, list[float]] = {}
# V1.6.3: the window used to keep an entry for every client identifier that ever failed
# (a host that fails fewer than threshold times leaves its list behind forever, and a
# token-spraying client can mint unbounded keys). Stale keys are pruned every
# _AUTH_FAILURE_PRUNE_EVERY calls and the map is hard-capped.
_AUTH_FAILURE_PRUNE_EVERY = 256
_AUTH_FAILURE_MAX_KEYS = int(os.environ.get("AV_AUTH_SPIKE_MAX_KEYS", "4096"))
_auth_failure_calls = 0


def _prune_auth_failure_window(now: float) -> None:
    stale = [k for k, ts in _AUTH_FAILURE_WINDOW.items()
             if not ts or now - ts[-1] >= AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS]
    for k in stale:
        _AUTH_FAILURE_WINDOW.pop(k, None)
    overflow = len(_AUTH_FAILURE_WINDOW) - _AUTH_FAILURE_MAX_KEYS
    if overflow > 0:
        # Drop the keys whose newest failure is oldest -- the least likely to still burst.
        for k, _ in sorted(_AUTH_FAILURE_WINDOW.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[:overflow]:
            _AUTH_FAILURE_WINDOW.pop(k, None)


# AV_AUTH_SPIKE_BACKEND=redis makes the burst count accurate across N replicas, reusing
# the same Lua INCR+EXPIRE primitive and fail-open posture as the rate limiter.
_AUTH_SPIKE_BACKEND = os.environ.get("AV_AUTH_SPIKE_BACKEND", "memory")


async def _note_auth_failure(key: str) -> bool:
    """Records one auth failure for `key`; returns True the moment this failure pushes
    the recent count (within the window) over the threshold -- the caller emits an
    anomaly exactly then, and only then. One async call shape for both backends is
    simpler than a sync/async split."""
    if _AUTH_SPIKE_BACKEND == "redis":
        try:
            redis_key = f"av:authfail:{key}"
            count = await cache._client.eval(
                rate_limit._INCR_AND_EXPIRE_LUA, 1, redis_key,
                int(AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS),
            )
        except Exception:
            return False  # fail open — a missed anomaly beats a 500 on every login
        if count >= AV_ANOMALY_AUTH_SPIKE_THRESHOLD:
            try:
                await cache._client.delete(redis_key)  # mirrors window.clear() below
            except Exception:
                pass
            return True
        return False

    import time as _time

    global _auth_failure_calls
    now = _time.monotonic()
    _auth_failure_calls += 1
    if _auth_failure_calls % _AUTH_FAILURE_PRUNE_EVERY == 0 or len(_AUTH_FAILURE_WINDOW) > _AUTH_FAILURE_MAX_KEYS:
        _prune_auth_failure_window(now)
    window = _AUTH_FAILURE_WINDOW.setdefault(key, [])
    window[:] = [t for t in window if now - t < AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS]
    window.append(now)
    if len(window) >= AV_ANOMALY_AUTH_SPIKE_THRESHOLD:
        _AUTH_FAILURE_WINDOW.pop(key, None)  # one burst -> exactly one anomaly; no residue
        return True
    return False


async def _emit_auth_spike_anomaly(identifier: str, reason: str) -> None:
    """Called from `require_token`'s 401 branch (no `db` dependency injected) -- opens
    its own short-lived session, fire-and-forget, so a burst of bad tokens never adds
    latency to the 401 response itself."""
    try:
        async with async_session_factory() as session:
            await _emit_event(session, None, "anomaly", {
                "type": "auth_spike", "identifier": identifier, "reason": reason,
                "threshold": AV_ANOMALY_AUTH_SPIKE_THRESHOLD,
                "window_secs": AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS,
            })
            await session.commit()
    except Exception:  # pragma: no cover — must never surface to the caller
        logger.exception("auth-spike anomaly emission failed")


def _detect_metric_jump(old_metrics: dict | None, new_metrics: dict | None) -> list[dict]:
    """Flags any metric present in both commits whose magnitude changed by more than
    `AV_ANOMALY_METRIC_JUMP_RATIO`x -- a coarse proxy, not a statistical outlier model.
    `old` == 0 is treated as "any nonzero new value is a jump" rather than dividing by zero."""
    old_metrics, new_metrics = old_metrics or {}, new_metrics or {}
    jumps = []
    for key, new_val in new_metrics.items():
        old_val = old_metrics.get(key)
        if not isinstance(new_val, (int, float)) or not isinstance(old_val, (int, float)):
            continue
        if old_val == 0:
            if new_val != 0:
                jumps.append({"metric": key, "old": old_val, "new": new_val, "ratio": None})
            continue
        ratio = abs(new_val - old_val) / abs(old_val)
        if ratio >= AV_ANOMALY_METRIC_JUMP_RATIO:
            jumps.append({"metric": key, "old": old_val, "new": new_val, "ratio": ratio})
    return jumps


async def _detect_commit_anomalies(db: AsyncSession, project_id: str, commit_hash: str,
                                   metrics: dict, parent_hash: str | None,
                                   new_tree_hash: str | None) -> None:
    """Best-effort: metric-jump and mass-rewrite detection against the parent commit.
    Never raises — a detector failing must never fail the commit it's inspecting."""
    if not parent_hash:
        return
    try:
        parent = (await db.execute(
            select(DBCommit).where(DBCommit.hash == parent_hash)
        )).scalar_one_or_none()
        if parent is None:
            return
        for jump in _detect_metric_jump(parent.metrics, metrics):
            await _emit_event(db, project_id, "anomaly", {
                "type": "metric_jump", "commit_hash": commit_hash,
                "parent_hash": parent_hash, **jump,
            })
        if parent.root_tree_hash and new_tree_hash:
            old_tree = await _resolve_tree_cached(db, parent.root_tree_hash)
            new_tree = await _resolve_tree_cached(db, new_tree_hash)
            diff = _summarize_tree_diff(old_tree, new_tree)
            # _summarize_tree_diff() nests these three lists under "files", not top-level.
            diff_files = diff.get("files") or {}
            changed_count = (len(diff_files.get("added") or []) + len(diff_files.get("removed") or [])
                            + len(diff_files.get("changed") or []))
            if changed_count >= AV_ANOMALY_MASS_REWRITE_FILES:
                await _emit_event(db, project_id, "anomaly", {
                    "type": "mass_rewrite", "commit_hash": commit_hash,
                    "parent_hash": parent_hash, "changed_files": changed_count,
                })
    except Exception:  # pragma: no cover — a detector bug must never break a push
        logger.exception("anomaly detection failed for commit %s", commit_hash)


async def _emit_event(db: AsyncSession, project_id: str | None, kind: str, payload: dict | None):
    """Appends one event row (flushed so the cursor id exists) and schedules signed
    webhook deliveries as a background task — never blocking or failing the mutation.
    With zero active webhooks no task is created at all: fire-and-forget tasks that
    open their own sessions must never become routine overhead (they leak connections
    across TestClient requests otherwise)."""
    row = DBEvent(project_id=project_id, kind=kind, payload=payload)
    db.add(row)
    await db.flush()
    await alerts.on_event(db, row)
    hook_count = (
        await db.execute(
            select(func.count()).select_from(DBWebhook).where(DBWebhook.active.is_(True))
        )
    ).scalar_one()
    if not hook_count:
        return row.id

    async def _deliver_later():
        try:
            async with async_session_factory() as session:
                hooks = (
                    await session.execute(select(DBWebhook).where(DBWebhook.active.is_(True)))
                ).scalars().all()
                await _deliver_webhooks(session, hooks,
                    {"id": row.id, "kind": kind, "project_id": project_id, "payload": payload})
                await session.commit()
        except Exception:  # pragma: no cover — delivery must never break the mutation
            logger.exception("webhook delivery scheduling failed")

    asyncio.create_task(_deliver_later())
    return row.id


def _sign(secret: str, body: bytes) -> str:
    return hmac_mod.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _event_body(event: dict) -> bytes:
    """The canonical signed body for an event dict {id, kind, project_id, payload}.

    Shared by first-attempt delivery AND retries so a retry reconstructs the
    byte-identical (and therefore signature-identical) payload."""
    import json as _json

    if event["kind"] == "alert":  # Slack and Teams incoming webhooks take exactly this
        return _json.dumps({"text": (event.get("payload") or {}).get("text", "")}).encode()

    return _json.dumps(
        {"id": event["id"], "kind": event["kind"], "project_id": event.get("project_id"), "payload": event.get("payload")},
        sort_keys=True,
    ).encode()


async def _deliver_one(hook, delivery: DBWebhookDelivery, event: dict,
                       db: AsyncSession | None = None) -> None:
    """One POST attempt for one hook, persisting the outcome onto its delivery row.

    Failure handling: attempt++ with next_retry_at scheduled at the retry interval;
    exhausting AV_WEBHOOK_MAX_ATTEMPTS dead-letters the row (status='dead'). The row is
    created 'pending' BEFORE the POST so a crash mid-delivery still leaves a retryable
    record rather than a silently dropped fan-out."""
    body = _event_body(event)
    headers = {
        "Content-Type": "application/json",
        "X-AV-Event-Id": str(event["id"]),
        "X-AV-Event-Kind": event["kind"],
        "X-AV-Signature": _sign(decrypt_value(hook.secret), body),
    }
    loop = asyncio.get_running_loop()

    def _post():
        import requests as _requests

        try:
            if edition.block_private_urls():
                resp = netguard.send("POST", hook.url, content=body, headers=headers, timeout=_WEBHOOK_TIMEOUT_SECS)
            else:
                resp = _requests.post(hook.url, data=body, headers=headers,
                                      timeout=_WEBHOOK_TIMEOUT_SECS)
            return resp.status_code, None
        except Exception as exc:
            return None, str(exc)

    status_code, error = await loop.run_in_executor(None, _post)
    now = utcnow_naive()
    if status_code is not None and 200 <= status_code < 300:
        delivery.status = "delivered"
        delivery.response_code = status_code
        delivery.last_error = None
        delivery.next_retry_at = None
        # A success clears the failure streak -- healthy again, not "N away from disabled".
        hook.last_success_at = now
        hook.consecutive_failures = 0
    else:
        delivery.attempt += 1
        delivery.response_code = status_code
        delivery.last_error = error or f"http_{status_code}"
        hook.last_failure_at = now
        hook.consecutive_failures = (hook.consecutive_failures or 0) + 1
        if delivery.attempt >= WEBHOOK_MAX_ATTEMPTS:
            delivery.status = "dead"
            logger.warning("webhook %s dead-lettered after %s attempts", hook.url,
                           delivery.attempt)
        else:
            delivery.status = "failed"
            # Exponential backoff: attempt 1->interval, 2->2x, 3->4x, ... capped at
            # WEBHOOK_RETRY_MAX_SECS so a chronically-broken endpoint doesn't hammer itself.
            backoff = min(WEBHOOK_RETRY_INTERVAL_SECS * (2 ** (delivery.attempt - 1)),
                          WEBHOOK_RETRY_MAX_SECS)
            delivery.next_retry_at = now + timedelta(seconds=backoff)
        # 0 (default) = never auto-disable. Only ever transitions active -> disabled,
        # never touches a webhook a human already turned off.
        if (WEBHOOK_DISABLE_AFTER > 0 and hook.active
                and hook.consecutive_failures >= WEBHOOK_DISABLE_AFTER):
            hook.active = False
            hook.disabled_reason = (
                f"auto-disabled after {hook.consecutive_failures} consecutive failed "
                f"deliveries (last: {delivery.last_error})"
            )
            logger.warning("webhook %s auto-disabled after %s consecutive failures",
                           hook.url, hook.consecutive_failures)
            if db is not None:
                await _emit_event(db, hook.project_id, "webhook_disabled", {
                    "webhook_id": hook.id, "url": hook.url,
                    "consecutive_failures": hook.consecutive_failures,
                })
                # System-triggered -- username None reads as "not a human action".
                _audit(db, None, "webhook.auto_disable", hook.project_id, {
                    "webhook_id": hook.id, "consecutive_failures": hook.consecutive_failures,
                }, status_code=200)


async def process_due_webhook_deliveries() -> int:
    """Re-drives every due pending/failed delivery (called by the interval worker and
    exposed to tests). Returns how many rows were re-attempted. Uses
    `system_session_factory` (bypass-RLS), since this worker is legitimately
    cross-tenant -- every tenant's due deliveries must be re-driven.

    `.with_for_update(skip_locked=True)` is what makes this safe under N replicas:
    without it, every replica's interval timer would independently re-deliver the SAME
    due rows. SKIP LOCKED makes this a claim-a-batch queue-consumer pattern instead --
    N replicas processing DIFFERENT due rows in parallel. Degrades to today's
    single-replica behavior at N=1.

    Deliberately the MINIMAL fix: holds the row lock across all 100 deliveries in this
    batch rather than releasing it before the outbound HTTP calls -- SKIP LOCKED alone
    already closes the duplication bug, which is the correctness-critical half.
    """
    now = utcnow_naive()
    delivered = 0
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        rows = (await db.execute(
            select(DBWebhookDelivery)
            .where(DBWebhookDelivery.status.in_(["pending", "failed"]))
            .where((DBWebhookDelivery.next_retry_at.is_(None))
                   | (DBWebhookDelivery.next_retry_at <= now))
            .limit(100)
            .with_for_update(skip_locked=True)
        )).scalars().all()
        for delivery in rows:
            hook = (await db.execute(
                select(DBWebhook).where(DBWebhook.id == delivery.webhook_id)
            )).scalar_one_or_none()
            # Hook deleted since scheduling → dead-letter the orphan instead of looping.
            if hook is None:
                delivery.status = "dead"
                delivery.last_error = "webhook deleted"
                continue
            if not hook.active:
                delivery.status = "dead"
                delivery.last_error = "webhook deactivated"
                continue
            event = {"id": delivery.event_id or -1, "kind": delivery.event_kind,
                     "project_id": delivery.project_id, "payload": delivery.payload}
            await _deliver_one(hook, delivery, event, db)
            delivered += 1
        await db.commit()
    return delivered


async def _deliver_webhooks(db: AsyncSession, hooks: list, event: dict) -> None:
    """POSTs the event to every matching active webhook, signed, in worker threads.
    Every attempt is persisted in webhook_deliveries BEFORE the request goes out and
    updated after; delivery rows ride the MUTATION's own transaction, so a rolled-back
    mutation never leaves phantom delivery records."""
    matching = [
        h for h in hooks
        if (h.project_id is None or h.project_id == event.get("project_id"))
        and (h.kinds is None or event["kind"] in h.kinds)
    ]
    if not matching:
        return

    for hook in matching:
        delivery = DBWebhookDelivery(
            webhook_id=hook.id, event_id=event["id"] if event["id"] >= 0 else None,
            event_kind=event["kind"], project_id=event.get("project_id"),
            payload=event.get("payload"), attempt=1, status="pending",
            next_retry_at=None,
        )
        db.add(delivery)
        await db.flush()
        await _deliver_one(hook, delivery, event, db)


# A monotonic counter stamped onto each new DBAuditLog row at CREATION time, read by
# database.py's `_chain_audit_log` before_flush listener to chain multiple rows added
# within the SAME flush in the order `_audit()` was actually called -- `session.new`
# itself has no ordering guarantee.
_audit_seq_counter = itertools.count()


def _audit(db: AsyncSession, username: str | None, action: str,
           project_id: str | None, details: dict | None = None,
           status_code: int | None = None):
    """Records one mutation. `status_code` captures the HTTP outcome the caller is about
    to return, so the trail answers "did it land?", not just "was it tried". The row's
    `chain_hash`/`signature` are populated later, by database.py's `before_flush` listener."""
    if AUDIT_ENABLED:
        row = DBAuditLog(username=username, action=action,
                         project_id=project_id, details=details,
                         status_code=status_code)
        row._chain_seq = next(_audit_seq_counter)
        db.add(row)


# (method, path) pairs for mutating routes DELIBERATELY not audited, each with a reason
# -- kept alongside a coverage test (tests/test_audit_coverage.py) that walks every
# mutating route and asserts it's either audited or listed here.
AUDIT_EXEMPT_ROUTES: frozenset[tuple[str, str]] = frozenset({
    # High-frequency, content-addressed, idempotent -- the meaningful signal is captured
    # by the commit.push audit row that references these object hashes.
    ("POST", "/api/objects/{hash}"),
    # Existence-check only -- never creates, deletes, or mutates anything.
    ("POST", "/api/sync/batch-objects"),
    # Nobody is signed in yet and nothing lasting changes; the approval itself is audited.
    ("POST", "/api/account/device/code"),
    ("POST", "/api/account/device/token"),
    # Every 15 minutes per device; a reused refresh token is audited.
    ("POST", "/api/account/refresh"),
    # Read-only multi-object download; the single-object GET is likewise unaudited.
    ("POST", "/api/sync/batch-download"),
    # A worker's heartbeat every few seconds; taking the job and its result are audited.
    ("POST", "/api/migration/jobs/{job_id}/progress"),
    # Says what given rules would answer; saves nothing.
    ("POST", "/api/org-rules/test"),
    # Both device-code endpoints mutate only an ephemeral Redis record; the
    # security-relevant event is the login itself, audited as `auth.oidc_login`.
    ("POST", "/api/auth/device/code"),
    ("POST", "/api/auth/device/token"),
    # The browser hand-off only moves an ephemeral Redis record (60 s code, rotating refresh);
    # the token it exchanges was issued, and audited, by the login that created it.
    ("POST", "/api/auth/handoff"),
    ("POST", "/api/auth/handoff/redeem"),
    ("POST", "/api/auth/handoff/refresh"),
    # Every few seconds per node: only its address and when it was seen. Joining and revoking are audited.
    ("POST", "/api/fabric/heartbeat"),
    # A short-lived statement of read access the caller already has, asked for before reading from a neighbour.
    ("POST", "/api/fabric/grant"),
})


AUDIT_ENABLED = os.environ.get("AV_AUDIT_LOG", "1") not in ("", "0", "false")


def _identity(request: Request) -> str | None:
    return getattr(request.state, "username", None)


@app.get("/api/events")
async def list_events(
    since: int = 0,
    project_id: Optional[str] = None,
    kinds: Optional[str] = None,
    run_id: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    wait: int = Query(0, ge=0, le=60),
    db: AsyncSession = Depends(get_session),
):
    """Resumable ordered event feed. wait=<secs> long-polls for at least one new row.
    `run_id` matches events whose payload carries that run id. Response also carries
    `gap`: true when `since` predates this project's oldest retained event id, so a
    resuming consumer can tell "I missed events" apart from "there are simply no new ones"."""
    kind_list = [k.strip() for k in kinds.split(",")] if kinds else None
    waited = 0.0

    async def _fetch():
        stmt = select(DBEvent).where(DBEvent.id > since)
        if project_id:
            stmt = stmt.where((DBEvent.project_id == project_id) | (DBEvent.project_id.is_(None)))
        if kind_list:
            stmt = stmt.where(DBEvent.kind.in_(kind_list))
        if run_id:
            stmt = stmt.where(DBEvent.payload["run_id"].as_string() == run_id)
        rows = (await db.execute(stmt.order_by(DBEvent.id.asc()).limit(limit))).scalars().all()
        return [
            {"id": e.id, "ts": e.ts.isoformat() if e.ts else None,
             "kind": e.kind, "project_id": e.project_id, "payload": e.payload}
            for e in rows
        ]

    events = await _fetch()
    while not events and wait > waited:
        await asyncio.sleep(0.5)
        waited += 0.5
        events = await _fetch()

    next_cursor = events[-1]["id"] if events else since

    gap = False
    if since > 0:
        oldest_stmt = select(func.min(DBEvent.id))
        if project_id:
            oldest_stmt = oldest_stmt.where(
                (DBEvent.project_id == project_id) | (DBEvent.project_id.is_(None)))
        oldest_id = (await db.execute(oldest_stmt)).scalar_one_or_none()
        gap = oldest_id is not None and since < oldest_id - 1
        return {"events": events, "next_cursor": next_cursor, "gap": gap,
                "oldest_id": oldest_id}
    return {"events": events, "next_cursor": next_cursor, "gap": False, "oldest_id": None}


QUERY_BEFORE_DAYS_DEFAULT = EVENT_RETENTION_DAYS


@app.delete("/api/events")
async def prune_events(request: Request, before_days: int = QUERY_BEFORE_DAYS_DEFAULT,
                       db: AsyncSession = Depends(get_session)):
    """Manual retention pruning (default also applied automatically during GC)."""
    from datetime import timedelta

    cutoff = utcnow_naive() - timedelta(days=max(before_days, 0))
    pairs = await holds.held_pairs(db)
    result = await db.execute(delete(DBEvent).where(DBEvent.ts < cutoff, *holds.removable_events(pairs)))
    await db.commit()
    _audit(db, _identity(request), "events.prune", None, {"deleted": result.rowcount, "before_days": before_days}, status_code=200)
    await db.commit()
    return {"deleted": result.rowcount, "held_projects": len(pairs)}


@app.post("/api/runs")
async def create_run(request: Request, run: Dict[str, Any] = Body(...),
                     db: AsyncSession = Depends(get_session)):
    run_id = run.get("id") or _new_uuid()
    project_id = run.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    exists = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}  # idempotent create (multi-agent safe)
    now = utcnow_naive()
    # v1.3.1 (RSI R1, todo.md A.1): kind ∈ {train, meta, scoring, eval} — a "meta" run
    # improves the improver itself, not the target model. Server-side validation (not just
    # a CLI click.Choice) because SDK/plugin callers post here directly too. Unknown kinds
    # fall back to "train" rather than 422ing — additive default, never a hard break for
    # an older/other-language client that starts sending its own custom kind string.
    kind = run.get("kind") or "train"
    if kind not in ("train", "meta", "scoring", "eval"):
        kind = "train"
    db_run = DBRun(
        id=run_id, project_id=project_id, name=run.get("name"),
        status="running", kind=kind, improver_id=run.get("improver_id"),
        parent_run_id=run.get("parent_run_id"),
        created_by=_identity(request), config_hash=run.get("config_hash"),
        code_pointer=run.get("code_pointer"), env_snapshot_id=run.get("env_snapshot_id"),
        created_at=now, updated_at=now,
    )
    db.add(db_run)
    await _emit_event(db, project_id, "run",
                      {"action": "started", "run_id": run_id, "name": run.get("name"),
                       "kind": kind})
    _audit(db, _identity(request), "run.create", project_id,
           {"run_id": run_id, "kind": kind}, status_code=201)
    await db.commit()
    return {"status": "created", "id": run_id}


@app.get("/api/runs")
async def list_runs(project_id: Optional[str] = None, status: Optional[str] = None,
                    parent_run_id: Optional[str] = None, kind: Optional[str] = None,
                    limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)):
    stmt = select(DBRun).order_by(DBRun.created_at.desc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    if status:
        stmt = stmt.where(DBRun.status == status)
    if parent_run_id:
        stmt = stmt.where(DBRun.parent_run_id == parent_run_id)
    if kind:  # v1.3.1
        stmt = stmt.where(DBRun.kind == kind)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"runs": [_run_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


def _run_to_dict(r: DBRun) -> dict:
    return {
        "id": r.id, "project_id": r.project_id, "name": r.name, "status": r.status,
        "kind": r.kind, "improver_id": r.improver_id,
        "parent_run_id": r.parent_run_id, "created_by": r.created_by,
        "code_pointer": r.code_pointer, "env_snapshot_id": r.env_snapshot_id,
        "avh_object_id": r.avh_object_id,
        "policy_outcome": r.policy_outcome,
        "integrity_signals": r.integrity_signals,
        "plan_id": r.plan_id, "budget_id": r.budget_id, "stop_reason": r.stop_reason,
        "metrics_summary": r.metrics_summary or {},
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str, db: AsyncSession = Depends(get_session)):
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    commit_rows = (await db.execute(
        select(DBRunCommit.commit_hash).where(DBRunCommit.run_id == run_id)
    )).scalars().all()
    d = _run_to_dict(r)
    d["commit_hashes"] = commit_rows
    return d


_DATASET_EXTS = {".parquet", ".csv", ".h5", ".hdf5", ".npz", ".npy", ".arrow",
                 ".jsonl", ".tfrecord", ".wav", ".flac"}


def _summarize_tree_diff(old_tree: dict, new_tree: dict) -> dict:
    """A server-OWNED semantic summary for the run-detail endpoint — deliberately NOT
    importing python/av_engine/semdiff.py (the server package has never depended on av_cli).
    Independently re-implemented but algorithmically identical, proven so by a shared
    golden fixture test so the two can never silently drift apart."""
    old_tree = old_tree or {}
    new_tree = new_tree or {}
    old_keys, new_keys = set(old_tree), set(new_tree)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    changed = sorted(
        p for p in (old_keys & new_keys)
        if (old_tree.get(p) or {}).get("hash") != (new_tree.get(p) or {}).get("hash")
    )

    def _layer_map(entry: dict) -> dict:
        return {l["name"]: l["hash"] for l in (entry.get("layers") or [])}

    def _chunk_hashes(entry: dict) -> set:
        return {c["hash"] for c in (entry.get("chunks") or [])}

    models = []
    for path in sorted(old_keys | new_keys):
        entry = new_tree.get(path) or {}
        if not entry.get("layers"):
            continue
        parent_entry = old_tree.get(path) or {}
        pmap, nmap = _layer_map(parent_entry), _layer_map(entry)
        moved = [name for name, h in nmap.items() if pmap.get(name) != h]
        total = len(nmap) or 1
        size_by_name = {l["name"]: l.get("size", 0) for l in (entry.get("layers") or [])}
        largest = sorted(
            ({"name": m, "size": size_by_name.get(m, 0)} for m in moved),
            key=lambda d: d["size"], reverse=True,
        )[:5]
        total_bytes = sum(size_by_name.values()) or 0
        moved_bytes = sum(size_by_name.get(m, 0) for m in moved)
        models.append({
            "path": path, "layers_changed": len(moved), "layers_total": len(nmap),
            "pct": round(len(moved) / total, 4), "moved": moved[:20],
            "largest_moved": largest, "bytes_changed": moved_bytes,
            "bytes_total": total_bytes,
            "pct_bytes": round(moved_bytes / total_bytes, 4) if total_bytes else 0.0,
        })

    chunks_reused = chunks_new = chunks_reused_bytes = chunks_new_bytes = 0
    for path in new_keys:
        entry = new_tree[path]
        chs = _chunk_hashes(entry)
        if not chs:
            continue
        parent_chs = _chunk_hashes(old_tree.get(path) or {})
        new_hashes = chs - parent_chs
        reused_hashes = chs & parent_chs
        chunks_new += len(new_hashes)
        chunks_reused += len(reused_hashes)
        size_by_hash = {c["hash"]: c.get("size", 0) for c in (entry.get("chunks") or [])}
        chunks_new_bytes += sum(size_by_hash.get(h, 0) for h in new_hashes)
        chunks_reused_bytes += sum(size_by_hash.get(h, 0) for h in reused_hashes)
    chunk_total = chunks_reused + chunks_new
    dedup_efficiency = round(chunks_reused / chunk_total, 4) if chunk_total else None
    chunk_total_bytes = chunks_reused_bytes + chunks_new_bytes
    dedup_efficiency_bytes = (
        round(chunks_reused_bytes / chunk_total_bytes, 4) if chunk_total_bytes else None
    )

    def _is_dataset(path: str) -> bool:
        low = path.lower()
        return any(low.endswith(e) for e in _DATASET_EXTS) or "dataset" in low

    datasets = sorted(
        p for p in (old_keys | new_keys)
        if _is_dataset(p)
        and (old_tree.get(p) or {}).get("hash") != (new_tree.get(p) or {}).get("hash")
        and p not in added
    )

    bytes_before = sum((e or {}).get("size") or 0 for e in old_tree.values())
    bytes_after = sum((e or {}).get("size") or 0 for e in new_tree.values())

    return {
        "files": {
            "added": [{"path": p, "kind": (new_tree.get(p) or {}).get("type")} for p in added],
            "removed": [{"path": p, "kind": (old_tree.get(p) or {}).get("type")} for p in removed],
            "changed": [{"path": p, "kind": (new_tree.get(p) or {}).get("type")
                        or (old_tree.get(p) or {}).get("type")} for p in changed],
        },
        "models": models,
        "chunks": {"reused": chunks_reused, "new": chunks_new,
                   "dedup_efficiency": dedup_efficiency,
                   "status": "measured" if chunk_total else "no_chunks",
                   "reused_bytes": chunks_reused_bytes, "new_bytes": chunks_new_bytes,
                   "dedup_efficiency_bytes": dedup_efficiency_bytes},
        "datasets": datasets,
        "totals": {"bytes_before": bytes_before, "bytes_after": bytes_after},
        "summary": f"+{len(added)} -{len(removed)} ~{len(changed)} file(s)",
    }


# Caps how many linked commits a run-summary resolves trees/metrics for -- bound the
# response size, never silently drop data without saying so (reports total_commits too).
_RUN_SUMMARY_MAX_COMMITS = 20
_RUN_SUMMARY_MAX_LINEAGE_DEPTH = 10


@app.get("/api/runs/{run_id}/summary")
async def get_run_summary(run_id: str, db: AsyncSession = Depends(get_session)):
    """One aggregate request for the WebUI run-detail view — lineage chain, linked
    commits, a SERVER-COMPUTED semantic summary over the two most recent commits' trees,
    and the env_snapshot_id/avh_object_id pointers. Replaces N individual
    GET /api/commits/{hash} calls."""
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")

    # Lineage chain: walk parent_run_id upward, same depth bound the client used.
    lineage = []
    cursor = r
    seen_ids = set()
    for _ in range(_RUN_SUMMARY_MAX_LINEAGE_DEPTH):
        if cursor.id in seen_ids:
            break  # pragma: no cover - defensive: parent_run_id cycles cannot be created through the API
        seen_ids.add(cursor.id)
        lineage.append({"id": cursor.id, "name": cursor.name, "status": cursor.status})
        if not cursor.parent_run_id:
            break
        cursor = (await db.execute(
            select(DBRun).where(DBRun.id == cursor.parent_run_id)
        )).scalar_one_or_none()
        if cursor is None:  # pragma: no cover - parent_run_id is a foreign key, so a dangling parent cannot exist
            break

    commit_hashes = (await db.execute(
        select(DBRunCommit.commit_hash).where(DBRunCommit.run_id == run_id)
    )).scalars().all()
    total_commits = len(commit_hashes)

    commit_rows = []
    if commit_hashes:
        commit_rows = (await db.execute(
            select(DBCommit)
            .where(DBCommit.hash.in_(commit_hashes))
            .order_by(DBCommit.timestamp.desc())
            .limit(_RUN_SUMMARY_MAX_COMMITS)
        )).scalars().all()

    commits_out = [
        {"hash": c.hash, "message": c.message, "metrics": c.metrics or {},
         "timestamp": c.timestamp.isoformat() if c.timestamp else None}
        for c in commit_rows
    ]

    semantic_summary = None
    if len(commit_rows) >= 2:
        newest, previous = commit_rows[0], commit_rows[1]
        old_tree = await resolve_tree(db, previous.root_tree_hash) if previous.root_tree_hash else {}
        new_tree = await resolve_tree(db, newest.root_tree_hash) if newest.root_tree_hash else {}
        semantic_summary = _summarize_tree_diff(old_tree, new_tree)

    return {
        "run": _run_to_dict(r),
        "lineage": lineage,
        "commits": commits_out,
        "total_commits": total_commits,
        "semantic_summary": semantic_summary,
        "env_snapshot_id": r.env_snapshot_id,
        "avh_object_id": r.avh_object_id,
    }


async def _fetch_run(db: AsyncSession, run_id: str) -> Optional[DBRun]:
    return (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()


# Full per-commit metric series and full lineage chain, both cursor-paginated --
# `/summary` keeps its capped inline copy; these exist for paging past the cap.
_RUN_METRICS_DEFAULT_LIMIT = 50
_RUN_METRICS_MAX_LIMIT = 500
_RUN_LINEAGE_DEFAULT_DEPTH = 50
_RUN_LINEAGE_MAX_DEPTH = 500


def _encode_run_commit_cursor(created_at: datetime, commit_hash: str) -> str:
    import base64

    raw = f"{created_at.isoformat()}|{commit_hash}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_run_commit_cursor(cursor: str) -> tuple[datetime, str]:
    import base64

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        ts_str, chash = raw.split("|", 1)
        return datetime.fromisoformat(ts_str), chash
    except Exception:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: {cursor!r}")


@app.get("/api/runs/{run_id}/metrics")
async def get_run_metrics(run_id: str, limit: int = _RUN_METRICS_DEFAULT_LIMIT,
                          cursor: Optional[str] = None,
                          db: AsyncSession = Depends(get_session)):
    """The full per-commit metric series for a run, oldest-linked-first (chart order),
    cursor-paginated. The uncapped complement to `/summary`'s capped, newest-first copy."""
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    limit = max(1, min(limit, _RUN_METRICS_MAX_LIMIT))

    stmt = (
        select(DBRunCommit.created_at, DBCommit)
        .join(DBCommit, DBCommit.hash == DBRunCommit.commit_hash)
        .where(DBRunCommit.run_id == run_id)
        .order_by(DBRunCommit.created_at.asc(), DBRunCommit.commit_hash.asc())
    )
    if cursor:
        cur_ts, cur_hash = _decode_run_commit_cursor(cursor)
        stmt = stmt.where(
            or_(DBRunCommit.created_at > cur_ts,
                and_(DBRunCommit.created_at == cur_ts, DBRunCommit.commit_hash > cur_hash))
        )
    rows = (await db.execute(stmt.limit(limit))).all()

    points = [
        {"hash": c.hash, "message": c.message, "metrics": c.metrics or {},
         "timestamp": c.timestamp.isoformat() if c.timestamp else None,
         "linked_at": linked_at.isoformat() if linked_at else None}
        for linked_at, c in rows
    ]
    next_cursor = (
        _encode_run_commit_cursor(rows[-1][0], rows[-1][1].hash) if len(rows) == limit else None
    )
    return {"run_id": run_id, "points": points, "limit": limit, "next_cursor": next_cursor}


@app.get("/api/runs/{run_id}/lineage")
async def get_run_lineage(run_id: str, depth: int = _RUN_LINEAGE_DEFAULT_DEPTH,
                          cursor: Optional[str] = None,
                          db: AsyncSession = Depends(get_session)):
    """The full parent_run_id chain, depth- and cursor-bounded per page -- the uncapped
    complement to `/summary`'s capped copy. `cursor` (a run id) resumes the walk from
    that run inclusive."""
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    if depth < 1 or depth > _RUN_LINEAGE_MAX_DEPTH:
        raise HTTPException(status_code=422,
                            detail=f"depth must be between 1 and {_RUN_LINEAGE_MAX_DEPTH}")

    node = r if not cursor else await _fetch_run(db, cursor)
    if cursor and node is None:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: unknown run {cursor!r}")

    chain: list = []
    seen: set = set()
    while len(chain) < depth:
        if node is None or node.id in seen:
            node = None
            break
        seen.add(node.id)
        chain.append({"id": node.id, "name": node.name, "status": node.status,
                      "project_id": node.project_id, "parent_run_id": node.parent_run_id})
        if not node.parent_run_id:
            node = None
            break
        node = await _fetch_run(db, node.parent_run_id)

    # `node` still points at the next unconsumed run only when the loop stopped because
    # the depth cap was hit — root/missing-parent/cycle all leave it None above, meaning
    # this page is the end of the chain.
    next_cursor = node.id if (len(chain) == depth and node is not None) else None
    return {"run_id": run_id, "lineage": chain, "next_cursor": next_cursor}


@app.post("/api/runs/{run_id}/policy-outcome")
async def set_run_policy_outcome(run_id: str, request: Request,
                                 body: Dict[str, Any] = Body(...),
                                 db: AsyncSession = Depends(get_session)):
    """Records the most recent `av promote`/`enforce_policy` decision for this run's
    active commit -- best-effort telemetry, never a gate itself."""
    decision = body.get("decision")
    if decision not in ("allow", "deny"):
        raise HTTPException(status_code=422, detail="decision must be 'allow' or 'deny'")
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    outcome = {"decision": decision, "rule": body.get("rule"), "at": utcnow_naive().isoformat()}
    r.policy_outcome = outcome
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.policy_outcome", r.project_id,
          {"run_id": run_id, **outcome}, status_code=200)
    await db.commit()
    return {"status": "recorded", "run_id": run_id, "policy_outcome": outcome}


@app.post("/api/runs/{run_id}/integrity-signals")
async def set_run_integrity_signals(run_id: str, request: Request,
                                    body: Dict[str, Any] = Body(...),
                                    db: AsyncSession = Depends(get_session)):
    """Records metric-gaming detection signals for a run -- `av run integrity-check`
    computes these client-side and reports them here, same best-effort telemetry
    contract as `policy-outcome` above."""
    signals = body.get("signals")
    if not isinstance(signals, dict):
        raise HTTPException(status_code=422, detail="signals must be a JSON object")
    r = await _fetch_run(db, run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    r.integrity_signals = signals
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.integrity_signals", r.project_id,
          {"run_id": run_id}, status_code=200)
    await db.commit()
    return {"status": "recorded", "run_id": run_id, "integrity_signals": signals}


@app.post("/api/runs/{run_id}/plan")
async def link_run_plan(run_id: str, request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Attaches an experiment plan to a run -- can happen at `av run start --plan ID` or
    any time after via `av plan attach`, since planning happens both before and mid-run."""
    plan_id = body.get("plan_id")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    plan = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=422, detail=f"Unknown plan: {plan_id}")
    r.plan_id = plan_id
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.plan_attach", r.project_id,
          {"run_id": run_id, "plan_id": plan_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "plan_id": plan_id}


@app.post("/api/runs/{run_id}/budget")
async def link_run_budget(run_id: str, request: Request, body: Dict[str, Any] = Body(...),
                          db: AsyncSession = Depends(get_session)):
    """Attaches a budget account to a run, same optional/anytime pattern as plan linking."""
    budget_id = body.get("budget_id")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    budget = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if not budget:
        raise HTTPException(status_code=422, detail=f"Unknown budget: {budget_id}")
    r.budget_id = budget_id
    r.updated_at = utcnow_naive()
    _audit(db, _identity(request), "run.budget_attach", r.project_id,
          {"run_id": run_id, "budget_id": budget_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "budget_id": budget_id}


@app.post("/api/runs/{run_id}/avh")
async def link_run_avh(run_id: str, request: Request,
                       body: Dict[str, Any] = Body(...),
                       db: AsyncSession = Depends(get_session)):
    """Explicit, OPT-IN pointer from a run to a published `.avh` context-memory object --
    set only by `av handoff --publish`, never implicitly. The object itself must already
    be uploaded via POST /api/objects/{hash} before this call links it."""
    avh_object_id = body.get("avh_object_id")
    if not avh_object_id or not re.match(r"^[a-f0-9]{64}$", avh_object_id):
        raise HTTPException(status_code=422, detail="avh_object_id must be a sha256 hex hash")
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    avh_exists_stmt = select(DBObject.hash).where(DBObject.hash == avh_object_id)
    cas_tenant_id = _cas_tenant_id(request)
    if cas_tenant_id is not None:
        avh_exists_stmt = avh_exists_stmt.where(DBObject.tenant_id == cas_tenant_id)
    exists = (await db.execute(avh_exists_stmt)).scalar_one_or_none()
    if not exists:
        raise HTTPException(status_code=422,
                            detail="avh_object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    r.avh_object_id = avh_object_id
    _audit(db, _identity(request), "run.avh_publish", r.project_id,
           {"run_id": run_id, "avh_object_id": avh_object_id}, status_code=200)
    await db.commit()
    return {"status": "linked", "run_id": run_id, "avh_object_id": avh_object_id}


@app.post("/api/runs/{run_id}/complete")
async def complete_run(run_id: str, request: Request,
                       body: Dict[str, Any] = Body(default={}),
                       db: AsyncSession = Depends(get_session)):
    return await _finish_run(run_id, request, "completed", body, db)


@app.post("/api/runs/{run_id}/fail")
async def fail_run(run_id: str, request: Request,
                   body: Dict[str, Any] = Body(default={}),
                   db: AsyncSession = Depends(get_session)):
    return await _finish_run(run_id, request, "failed", body, db)


async def _finish_run(run_id: str, request: Request, status: str, body: dict, db: AsyncSession):
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    r.status = status
    r.completed_at = utcnow_naive()
    r.updated_at = r.completed_at
    if isinstance(body, dict) and body.get("metrics_summary"):
        r.metrics_summary = {**(r.metrics_summary or {}), **body["metrics_summary"]}
    await _emit_event(db, r.project_id, "run", {"action": status, "run_id": run_id})
    _audit(db, _identity(request), f"run.{status}", r.project_id, {"run_id": run_id}, status_code=200)
    await db.commit()
    return {"status": status, "id": run_id}


# ---------------------------------------------------------------------------
# RSI R1 (v1.3.1): improver versioning, self-edit change sets, signed policy packs,
# capability canaries, project freeze. Every artifact row here indexes a CAS object
# uploaded through the normal object flow BEFORE this call, mirroring `link_run_avh()`.
# ---------------------------------------------------------------------------

async def _object_exists(db: AsyncSession, object_id: str, cas_tenant_id: str | None = None) -> bool:
    """`cas_tenant_id`: None under `shared` isolation (unscoped). Under `isolated` mode,
    scoped to the caller's own tenant so a caller can't "prove" they hold an object
    merely because some other tenant uploaded identical content."""
    stmt = select(DBObject.hash).where(DBObject.hash == object_id)
    if cas_tenant_id is not None:
        stmt = stmt.where(DBObject.tenant_id == cas_tenant_id)
    return bool((await db.execute(stmt)).scalar_one_or_none())


def _require_uploaded_object_id(field: str, object_id: Optional[str]) -> str:
    if not object_id or not re.match(r"^[a-f0-9]{64}$", object_id):
        raise HTTPException(status_code=422, detail=f"{field} must be a sha256 hex hash")
    return object_id


# --- Improver versions -------------------------------------------------------

@app.post("/api/improvers", dependencies=[Depends(require_scope("improver:write"))])
async def create_improver_version(request: Request, body: Dict[str, Any] = Body(...),
                                  db: AsyncSession = Depends(get_session)):
    """Registers one improver version -- idempotent by client-generated id, same
    lazy/ordering-safe contract as `POST /api/runs`."""
    improver_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    manifest_object_id = _require_uploaded_object_id("manifest_object_id", body.get("manifest_object_id"))
    exists = (await db.execute(
        select(DBImproverVersion).where(DBImproverVersion.id == improver_id)
    )).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, manifest_object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="manifest_object_id must reference an already-uploaded "
                                   "object (POST /api/objects/{hash} first)")
    row = DBImproverVersion(
        id=improver_id, project_id=project_id, manifest_object_id=manifest_object_id,
        parent_id=body.get("parent_id"), created_by=_identity(request),
        created_at=utcnow_naive(),
    )
    db.add(row)
    await _emit_event(db, project_id, "improver",
                      {"action": "registered", "improver_id": improver_id,
                       "parent_id": row.parent_id})
    _audit(db, _identity(request), "improver.register", project_id,
           {"improver_id": improver_id, "parent_id": row.parent_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": improver_id}


def _improver_to_dict(r: DBImproverVersion) -> dict:
    return {"id": r.id, "project_id": r.project_id,
            "manifest_object_id": r.manifest_object_id, "parent_id": r.parent_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/improvers")
async def list_improver_versions(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                                 offset: int = Query(0, ge=0), db: AsyncSession = Depends(get_session)):
    stmt = select(DBImproverVersion).order_by(DBImproverVersion.created_at.desc())
    if project_id:
        stmt = stmt.where(DBImproverVersion.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"improvers": [_improver_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


async def _fetch_improver(db: AsyncSession, improver_id: str) -> Optional[DBImproverVersion]:
    return (await db.execute(
        select(DBImproverVersion).where(DBImproverVersion.id == improver_id)
    )).scalar_one_or_none()


@app.get("/api/improvers/{improver_id}")
async def get_improver_version(improver_id: str, db: AsyncSession = Depends(get_session)):
    row = await _fetch_improver(db, improver_id)
    if not row:
        raise HTTPException(status_code=404, detail="Improver version not found")
    return _improver_to_dict(row)


IMPROVER_PROMOTION_EVENT = "improver_promotion"
_BRANCH_NAME = re.compile(r"(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")


async def _read_cas_text(db: AsyncSession, object_id: str | None, tenant_id: str | None) -> Optional[str]:
    """One stored object as text, from disk or from the workspace's bucket. `tenant_id` is the CAS scope."""
    path = storage.get_object_path(object_id, tenant_id) if object_id else None
    if path:
        try:
            return b"".join(objcodec.iter_object(Path(path))).decode("utf-8", errors="replace")
        except (OSError, objcodec.CodecError):
            return None
    data = await own_storage.read_bytes(db, tenant_id or DEFAULT_TENANT_ID, object_id) if object_id else None
    return None if data is None else data.decode("utf-8", errors="replace")


async def _read_cas_json(db: AsyncSession, object_id: str | None, tenant_id: str | None) -> Optional[dict]:
    try:
        doc = json.loads(await _read_cas_text(db, object_id, tenant_id) or "")
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


async def _evaluate_improver_promotion(db: AsyncSession, row: DBImproverVersion, policy: dict,
                                       tenant_id: str | None) -> tuple[bool, str, Optional[str]]:
    """The server-side dual gate: each rule the project's published policy pack arms for the branch, in order.
    `(allowed, reason, deciding_rule)` on the first denial."""
    if policy.get("require_canaries"):
        latest = (await db.execute(
            select(DBCanaryResult).where(DBCanaryResult.improver_id == row.id).order_by(DBCanaryResult.id.desc()).limit(1)
        )).scalar_one_or_none()
        if latest is None or not latest.passed:
            return False, "require_canaries: no passing canary result found", "require_canaries"
    if policy.get("require_signature"):
        from av_core import signing

        ok, why = signing.verify_object(await _read_cas_json(db, row.manifest_object_id, tenant_id) or {})
        if not ok:
            return False, f"require_signature: {why}", "require_signature"
    if policy.get("require_review"):
        from av_cli.review_gate import review_decision

        decisions = list((await db.execute(
            select(DBReview.decision).where(DBReview.target_type == "improver", DBReview.target_id == row.id)
        )).scalars().all())
        open_critiques = (await db.execute(
            select(func.count()).select_from(DBCritique).where(
                DBCritique.target_type == "improver", DBCritique.target_id == row.id, DBCritique.status == "open")
        )).scalar_one()
        ok, why = review_decision(decisions, open_critiques)
        if not ok:
            return False, why or "require_review", "require_review"
    return True, "improver policy satisfied", None


@app.post("/api/improvers/{improver_id}/promote", dependencies=[Depends(require_scope("improver:write"))])
async def promote_improver(improver_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                           db: AsyncSession = Depends(get_session)):
    """The registry's own promotion decision. The policy is the `improver_policies[branch]` entry of the project's latest
    published policy pack, so a client cannot bypass it by editing a local file; `force` needs the `admin` scope and is
    audited. Always answers 200 with `allowed`; the decision is recorded as an `improver_promotion` event
    (`dry_run` evaluates without recording)."""
    row = await _fetch_improver(db, improver_id)
    if not row:
        raise HTTPException(status_code=404, detail="Improver version not found")
    branch = body.get("into_branch", "main")
    if not isinstance(branch, str) or not _BRANCH_NAME.fullmatch(branch):
        raise HTTPException(status_code=422, detail="into_branch must be a plain branch name")
    force, dry_run = bool(body.get("force")), bool(body.get("dry_run"))
    scopes = getattr(request.state, "scopes", None) or ["*"]
    if force and not authz_module.has_scope(scopes, "admin"):
        raise HTTPException(status_code=403, detail={"error": "scope_denied", "required_scope": "admin"})
    tenant_id = _cas_tenant_id(request)
    frozen = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == row.project_id))).scalar_one_or_none()
    pack = (await db.execute(
        select(DBPolicyPack).where(DBPolicyPack.project_id == row.project_id)
        .order_by(DBPolicyPack.created_at.desc()).limit(1))).scalar_one_or_none()
    published = await _read_cas_json(db, pack.object_id, tenant_id) if pack else None
    policy = ((published or {}).get("improver_policies") or {}).get(branch)
    policy = org_rules.stricter_improver_policy(
        policy, await org_rules.of(db, _principal(request).tenant_id), branch)

    if frozen and frozen.frozen:
        allowed, reason, rule = False, f"project is frozen: {frozen.reason or 'no reason given'}", "frozen"
    elif force and policy:
        allowed, reason, rule = True, f"improver policy BYPASSED via force on '{branch}'", "force"
    elif not policy:
        allowed, reason, rule = True, "no improver policy in the published policy pack", None
    else:
        allowed, reason, rule = await _evaluate_improver_promotion(db, row, policy, tenant_id)
    decision = {"improver_id": row.id, "into_branch": branch, "allowed": allowed, "rule": rule, "reason": reason,
                "policy_pack_id": pack.id if pack else None, "decided_by": _identity(request)}
    if dry_run:
        return {**decision, "event_id": None, "dry_run": True}
    event_id = await _emit_event(db, row.project_id, IMPROVER_PROMOTION_EVENT, decision)
    _audit(db, _identity(request), "improver.promote", row.project_id, decision, status_code=200 if allowed else 403)
    await db.commit()
    return {**decision, "event_id": event_id}


@app.get("/api/improver-promotions")
async def list_improver_promotions(project_id: str, into_branch: str = "main", limit: int = Query(20, ge=1, le=200),
                                   db: AsyncSession = Depends(get_session)):
    """The newest allowed promotion for a branch (`current`, what a deployment should run) plus recent decisions."""
    events = (await db.execute(
        select(DBEvent).where(DBEvent.project_id == project_id, DBEvent.kind == IMPROVER_PROMOTION_EVENT)
        .order_by(DBEvent.id.desc()).limit(500))).scalars().all()
    mine = [e for e in events if (e.payload or {}).get("into_branch") == into_branch]
    current = next((e for e in mine if (e.payload or {}).get("allowed")), None)
    shape = lambda e: {"event_id": e.id, "at": e.ts.isoformat() if e.ts else None, **(e.payload or {})}  # noqa: E731
    return {"project_id": project_id, "into_branch": into_branch,
            "current": shape(current) if current else None, "history": [shape(e) for e in mine[:limit]]}


_IMPROVER_LINEAGE_MAX_DEPTH = 500


@app.get("/api/improvers/{improver_id}/lineage")
async def get_improver_lineage(improver_id: str, depth: int = 50, cursor: Optional[str] = None,
                               db: AsyncSession = Depends(get_session)):
    """Parent-chain walk, depth/cursor-bounded with a cycle guard — same shape as
    `GET /api/runs/{id}/lineage` (see that endpoint's docstring for the paging contract)."""
    r = await _fetch_improver(db, improver_id)
    if not r:
        raise HTTPException(status_code=404, detail="Improver version not found")
    if depth < 1 or depth > _IMPROVER_LINEAGE_MAX_DEPTH:
        raise HTTPException(status_code=422,
                            detail=f"depth must be between 1 and {_IMPROVER_LINEAGE_MAX_DEPTH}")

    node = r if not cursor else await _fetch_improver(db, cursor)
    if cursor and node is None:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: unknown improver {cursor!r}")

    chain: list = []
    seen: set = set()
    while len(chain) < depth:
        if node is None or node.id in seen:
            node = None
            break
        seen.add(node.id)
        chain.append(_improver_to_dict(node))
        if not node.parent_id:
            node = None
            break
        node = await _fetch_improver(db, node.parent_id)

    next_cursor = node.id if (len(chain) == depth and node is not None) else None
    return {"improver_id": improver_id, "lineage": chain, "next_cursor": next_cursor}


# --- Change sets (self-edit proposals) ---------------------------------------

@app.post("/api/change-sets", dependencies=[Depends(require_scope("improver:write"))])
async def create_change_set(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    cs_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    risk = body.get("risk")
    if risk is not None and risk not in ("low", "medium", "high"):
        raise HTTPException(status_code=422, detail="risk must be one of low/medium/high")
    now = utcnow_naive()
    row = DBChangeSet(
        id=cs_id, project_id=project_id, improver_id=body.get("improver_id"),
        object_id=object_id, status="proposed", risk=risk,
        created_by=_identity(request), created_at=now, updated_at=now,
    )
    db.add(row)
    await _emit_event(db, project_id, "change_set",
                      {"action": "proposed", "change_set_id": cs_id, "risk": risk})
    _audit(db, _identity(request), "improver.propose", project_id,
          {"change_set_id": cs_id, "risk": risk}, status_code=201)
    await db.commit()
    return {"status": "created", "id": cs_id}


def _change_set_to_dict(r: DBChangeSet) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "object_id": r.object_id, "status": r.status, "risk": r.risk,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


@app.get("/api/change-sets")
async def list_change_sets(project_id: Optional[str] = None, status: Optional[str] = None,
                           improver_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                           offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBChangeSet).order_by(DBChangeSet.created_at.desc())
    if project_id:
        stmt = stmt.where(DBChangeSet.project_id == project_id)
    if status:
        stmt = stmt.where(DBChangeSet.status == status)
    if improver_id:
        stmt = stmt.where(DBChangeSet.improver_id == improver_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"change_sets": [_change_set_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@app.get("/api/change-sets/{cs_id}")
async def get_change_set(cs_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Change set not found")
    return _change_set_to_dict(row)


_CHANGE_SET_TRANSITIONS = {
    "proposed": {"approved", "rejected"},
    "approved": {"applied", "rejected"},
    "applied": {"rolled_back"},
    "rejected": set(),
    "rolled_back": set(),
}


@app.post("/api/change-sets/{cs_id}/status",
         dependencies=[Depends(require_scope("improver:write"))])
async def update_change_set_status(cs_id: str, request: Request,
                                   body: Dict[str, Any] = Body(...),
                                   db: AsyncSession = Depends(get_session)):
    """Transitions a change set's lifecycle state. Only the transitions declared in
    `_CHANGE_SET_TRANSITIONS` are legal (proposed -> approved|rejected -> applied ->
    rolled_back) — an illegal jump (e.g. straight to "applied") is a 422, not a silent
    overwrite, so `av improver apply` can never apply something nobody approved."""
    new_status = body.get("status")
    row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == cs_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Change set not found")
    allowed = _CHANGE_SET_TRANSITIONS.get(row.status, set())
    if new_status not in allowed:
        raise HTTPException(
            status_code=422,
            detail=f"Cannot transition change set from '{row.status}' to '{new_status!r}' "
                   f"(allowed: {sorted(allowed) or 'none — terminal state'})",
        )
    row.status = new_status
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "change_set",
                      {"action": new_status, "change_set_id": cs_id})
    _audit(db, _identity(request), f"improver.{new_status}", row.project_id,
          {"change_set_id": cs_id}, status_code=200)
    await db.commit()
    return {"status": "updated", "id": cs_id, "new_status": new_status}


# --- Policy packs (signed, hash-chained, append-only) ------------------------

@app.post("/api/policy-packs", dependencies=[Depends(require_scope("policy:write"))])
async def create_policy_pack(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Publishes one signed policy pack onto the project's append-only chain.

    `chain_hash = sha256(f"{prev_id or ''}:{object_id}")` — each pack cryptographically
    commits to its predecessor, so the SEQUENCE of promotion-rule changes is tamper-
    evident (not just each pack's own signature), the same "detect silent history
    rewrites" property an append-only audit log gives you. There is deliberately no
    PUT/DELETE route for this table — publishing a new pack is the only mutation."""
    pack_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBPolicyPack).where(DBPolicyPack.id == pack_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    prev_id = body.get("prev_id")
    if prev_id:
        prev_exists = (await db.execute(
            select(DBPolicyPack.id).where(DBPolicyPack.id == prev_id)
        )).scalar_one_or_none()
        if not prev_exists:
            raise HTTPException(status_code=422,
                                detail=f"prev_id {prev_id!r} is not a known policy pack")
    chain_hash = hashlib.sha256(f"{prev_id or ''}:{object_id}".encode()).hexdigest()
    row = DBPolicyPack(
        id=pack_id, project_id=project_id, object_id=object_id, prev_id=prev_id,
        chain_hash=chain_hash, published_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    await _emit_event(db, project_id, "policy",
                      {"action": "published", "policy_pack_id": pack_id, "prev_id": prev_id})
    # A policy change is itself a security-relevant signal worth a dedicated anomaly
    # feed, regardless of direction (tightened or loosened).
    await _emit_event(db, project_id, "anomaly", {
        "type": "policy_change", "policy_pack_id": pack_id, "prev_id": prev_id,
    })
    _audit(db, _identity(request), "policy.pack_publish", project_id,
          {"policy_pack_id": pack_id, "prev_id": prev_id, "chain_hash": chain_hash},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": pack_id, "chain_hash": chain_hash}


def _policy_pack_to_dict(r: DBPolicyPack) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "prev_id": r.prev_id, "chain_hash": r.chain_hash,
            "published_by": r.published_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/policy-packs")
async def list_policy_packs(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                            offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBPolicyPack).order_by(DBPolicyPack.created_at.desc())
    if project_id:
        stmt = stmt.where(DBPolicyPack.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"policy_packs": [_policy_pack_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@app.get("/api/policy-packs/latest")
async def get_latest_policy_pack(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBPolicyPack).where(DBPolicyPack.project_id == project_id)
        .order_by(DBPolicyPack.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No policy pack published for this project")
    return _policy_pack_to_dict(row)


@app.get("/api/policy-packs/{pack_id}")
async def get_policy_pack(pack_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBPolicyPack).where(DBPolicyPack.id == pack_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Policy pack not found")
    return _policy_pack_to_dict(row)


# --- Capability canaries ------------------------------------------------------

@app.post("/api/canary-results")
async def report_canary_result(request: Request, body: Dict[str, Any] = Body(...),
                               db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    improver_id = body.get("improver_id")
    suite_object_id = _require_uploaded_object_id("suite_object_id", body.get("suite_object_id"))
    if not project_id or not improver_id:
        raise HTTPException(status_code=422, detail="project_id and improver_id are required")
    if not await _object_exists(db, suite_object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="suite_object_id must reference an already-uploaded "
                                   "object (POST /api/objects/{hash} first)")
    passed = bool(body.get("passed"))
    row = DBCanaryResult(
        project_id=project_id, improver_id=improver_id, suite_object_id=suite_object_id,
        passed=passed, details=body.get("details"), run_id=body.get("run_id"),
        created_at=utcnow_naive(),
    )
    db.add(row)
    await db.flush()
    await _emit_event(db, project_id, "canary",
                      {"action": "recorded", "improver_id": improver_id, "passed": passed,
                       "canary_result_id": row.id})
    _audit(db, _identity(request), "canary.run", project_id,
          {"improver_id": improver_id, "passed": passed}, status_code=201)
    await db.commit()
    return {"status": "recorded", "id": row.id, "passed": passed}


def _canary_result_to_dict(r: DBCanaryResult) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "suite_object_id": r.suite_object_id, "passed": r.passed,
            "details": r.details, "run_id": r.run_id,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/canary-results")
async def list_canary_results(project_id: Optional[str] = None, improver_id: Optional[str] = None,
                              limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                              db: AsyncSession = Depends(get_session)):
    stmt = select(DBCanaryResult).order_by(DBCanaryResult.created_at.desc())
    if project_id:
        stmt = stmt.where(DBCanaryResult.project_id == project_id)
    if improver_id:
        stmt = stmt.where(DBCanaryResult.improver_id == improver_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"canary_results": [_canary_result_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


# --- Project freeze (kill-switch) ---------------------------------------------

def _freeze_to_dict(project_id: str, row: Optional[DBProjectFreeze]) -> dict:
    if row is None:
        return {"project_id": project_id, "frozen": False, "reason": None,
                "frozen_by": None, "frozen_at": None}
    return {"project_id": row.project_id, "frozen": row.frozen, "reason": row.reason,
            "frozen_by": row.frozen_by,
            "frozen_at": row.frozen_at.isoformat() if row.frozen_at else None}


@app.get("/api/freeze/{project_id}")
async def get_freeze_state(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == project_id)
    )).scalar_one_or_none()
    return _freeze_to_dict(project_id, row)


@app.post("/api/freeze/{project_id}", dependencies=[Depends(require_scope("admin"))])
async def set_freeze_state(project_id: str, request: Request, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_session)):
    """Global per-project kill-switch: while frozen, both the client and this scope-gated
    route refuse every write except reads and rollback -- a rogue local client can't
    just skip the client-side check. Requires the `admin` scope."""
    frozen = bool(body.get("frozen"))
    row = (await db.execute(
        select(DBProjectFreeze).where(DBProjectFreeze.project_id == project_id)
    )).scalar_one_or_none()
    now = utcnow_naive()
    if row is None:
        row = DBProjectFreeze(project_id=project_id, frozen=frozen, reason=body.get("reason"),
                              frozen_by=_identity(request) if frozen else None,
                              frozen_at=now if frozen else None, updated_at=now)
        db.add(row)
    else:
        row.frozen = frozen
        row.reason = body.get("reason") if frozen else None
        row.frozen_by = _identity(request) if frozen else None
        row.frozen_at = now if frozen else None
        row.updated_at = now
    await _emit_event(db, project_id, "freeze",
                      {"action": "frozen" if frozen else "unfrozen", "reason": row.reason})
    _audit(db, _identity(request), "freeze.set", project_id,
          {"frozen": frozen, "reason": row.reason}, status_code=200)
    await db.commit()
    return _freeze_to_dict(project_id, row)


# ---------------------------------------------------------------------------
# RSI R2 (v1.3.1): task/eval registry, eval integrity, held-out eval vault, blind
# scoring, external adapters.
# ---------------------------------------------------------------------------

@app.post("/api/eval/suites", dependencies=[Depends(require_scope("eval:write"))])
async def create_eval_suite(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    suite_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBEvalSuite).where(DBEvalSuite.id == suite_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object "
                                   "(POST /api/objects/{hash} first)")
    now = utcnow_naive()
    row = DBEvalSuite(id=suite_id, project_id=project_id, object_id=object_id,
                      name=body.get("name"), blind=bool(body.get("blind")),
                      created_by=_identity(request), created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "eval",
                      {"action": "suite_registered", "suite_id": suite_id})
    _audit(db, _identity(request), "eval.register", project_id, {"suite_id": suite_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": suite_id}


def _eval_suite_to_dict(r: DBEvalSuite) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "name": r.name, "frozen": r.frozen, "blind": r.blind,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/eval/suites")
async def list_eval_suites(project_id: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                           offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalSuite).order_by(DBEvalSuite.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalSuite.project_id == project_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"suites": [_eval_suite_to_dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


async def _fetch_eval_suite(db: AsyncSession, suite_id: str) -> Optional[DBEvalSuite]:
    return (await db.execute(select(DBEvalSuite).where(DBEvalSuite.id == suite_id))).scalar_one_or_none()


@app.get("/api/eval/suites/{suite_id}")
async def get_eval_suite(suite_id: str, db: AsyncSession = Depends(get_session)):
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    return _eval_suite_to_dict(row)


@app.put("/api/eval/suites/{suite_id}", dependencies=[Depends(require_scope("eval:write"))])
async def update_eval_suite(suite_id: str, request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    """Rejects ANY mutation of a frozen suite with 409 -- a training run may not modify
    the eval it's scored against, enforced server-side rather than by convention."""
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    if row.frozen:
        raise HTTPException(status_code=409, detail="Eval suite is frozen and cannot be modified")
    if "object_id" in body:
        object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
        if not await _object_exists(db, object_id, _cas_tenant_id(request)):
            raise HTTPException(status_code=422,
                                detail="object_id must reference an already-uploaded object")
        row.object_id = object_id
    if "name" in body:
        row.name = body["name"]
    if "blind" in body:
        row.blind = bool(body["blind"])
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), "eval.update", row.project_id, {"suite_id": suite_id},
          status_code=200)
    await db.commit()
    return _eval_suite_to_dict(row)


@app.post("/api/eval/suites/{suite_id}/freeze", dependencies=[Depends(require_scope("eval:write"))])
async def freeze_eval_suite(suite_id: str, request: Request,
                            db: AsyncSession = Depends(get_session)):
    row = await _fetch_eval_suite(db, suite_id)
    if not row:
        raise HTTPException(status_code=404, detail="Eval suite not found")
    row.frozen = True
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "eval", {"action": "suite_frozen", "suite_id": suite_id})
    _audit(db, _identity(request), "eval.freeze", row.project_id, {"suite_id": suite_id},
          status_code=200)
    await db.commit()
    return _eval_suite_to_dict(row)


# --- Eval results (the held-out vault + blind scoring) ------------------------

@app.post("/api/eval/results", dependencies=[Depends(require_scope("scorer"))])
async def create_eval_result(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Requiring the `scorer` scope IS the held-out eval vault's enforcement -- a
    trainer's token (no `scorer` scope) is rejected here with 403. No separate
    mechanism needed."""
    project_id = body.get("project_id")
    suite_id = body.get("suite_id")
    if not project_id or not suite_id:
        raise HTTPException(status_code=422, detail="project_id and suite_id are required")
    suite = await _fetch_eval_suite(db, suite_id)
    if not suite:
        raise HTTPException(status_code=422, detail=f"Unknown eval suite: {suite_id}")
    row = DBEvalResult(
        project_id=project_id, suite_id=suite_id, run_id=body.get("run_id"),
        score=body.get("score"), details=body.get("details"),
        revealed=not suite.blind, scored_by=_identity(request), created_at=utcnow_naive(),
    )
    db.add(row)
    await db.flush()
    await _emit_event(db, project_id, "eval",
                      {"action": "scored", "suite_id": suite_id, "eval_result_id": row.id,
                       "run_id": row.run_id})
    _audit(db, _identity(request), "eval.score", project_id,
          {"suite_id": suite_id, "eval_result_id": row.id}, status_code=201)
    await db.commit()
    return {"status": "recorded", "id": row.id, "revealed": row.revealed}


def _eval_result_to_dict(r: DBEvalResult, redact: bool) -> dict:
    """`redact=True` (a non-scorer reader against an unrevealed blind result) hides the
    score/details entirely -- the reader learns a result EXISTS, not its VALUE."""
    if redact and not r.revealed:
        return {"id": r.id, "project_id": r.project_id, "suite_id": r.suite_id,
                "run_id": r.run_id, "revealed": False, "score": None, "details": None}
    return {"id": r.id, "project_id": r.project_id, "suite_id": r.suite_id,
            "run_id": r.run_id, "revealed": r.revealed, "score": r.score,
            "details": r.details, "scored_by": r.scored_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/eval/results")
async def list_eval_results(request: Request, project_id: Optional[str] = None,
                            suite_id: Optional[str] = None, run_id: Optional[str] = None,
                            limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalResult).order_by(DBEvalResult.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalResult.project_id == project_id)
    if suite_id:
        stmt = stmt.where(DBEvalResult.suite_id == suite_id)
    if run_id:
        stmt = stmt.where(DBEvalResult.run_id == run_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    scopes = getattr(request.state, "scopes", None) or ["*"]
    redact = not ("*" in scopes or "scorer" in scopes)
    return {"eval_results": [_eval_result_to_dict(r, redact) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@app.post("/api/eval/results/{result_id}/reveal", dependencies=[Depends(require_scope("scorer"))])
async def reveal_eval_result(result_id: int, request: Request,
                             db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBEvalResult).where(DBEvalResult.id == result_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Eval result not found")
    row.revealed = True
    await _emit_event(db, row.project_id, "eval",
                      {"action": "revealed", "eval_result_id": result_id})
    _audit(db, _identity(request), "eval.reveal", row.project_id,
          {"eval_result_id": result_id}, status_code=200)
    await db.commit()
    return _eval_result_to_dict(row, redact=False)


# --- External eval adapters (todo.md F.27) ------------------------------------

@app.post("/api/eval/adapters", dependencies=[Depends(require_scope("eval:write"))])
async def create_eval_adapter(request: Request, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_session)):
    adapter_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    name = body.get("name")
    command = body.get("command")
    if not project_id or not name:
        raise HTTPException(status_code=422, detail="project_id and name are required")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
        raise HTTPException(status_code=422, detail="command must be a non-empty list of strings")
    exists = (await db.execute(select(DBEvalAdapter).where(DBEvalAdapter.id == adapter_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    row = DBEvalAdapter(id=adapter_id, project_id=project_id, name=name, command=command,
                        created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "eval.adapter_register", project_id,
          {"adapter_id": adapter_id, "name": name}, status_code=201)
    await db.commit()
    return {"status": "created", "id": adapter_id}


@app.get("/api/eval/adapters")
async def list_eval_adapters(project_id: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                             db: AsyncSession = Depends(get_session)):
    stmt = select(DBEvalAdapter).order_by(DBEvalAdapter.created_at.desc())
    if project_id:
        stmt = stmt.where(DBEvalAdapter.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"adapters": [{"id": r.id, "project_id": r.project_id, "name": r.name,
                          "command": r.command, "created_by": r.created_by,
                          "created_at": r.created_at.isoformat() if r.created_at else None}
                         for r in rows]}


# --- Curriculum tasks (todo.md B.8) -------------------------------------------

@app.post("/api/tasks")
async def create_task(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    task_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    title = body.get("title")
    if not project_id or not title:
        raise HTTPException(status_code=422, detail="project_id and title are required")
    exists = (await db.execute(select(DBTask).where(DBTask.id == task_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    now = utcnow_naive()
    row = DBTask(id=task_id, project_id=project_id, title=title,
                description=body.get("description"), difficulty=body.get("difficulty"),
                status="proposed", created_by=_identity(request), created_at=now, updated_at=now)
    db.add(row)
    _audit(db, _identity(request), "task.propose", project_id, {"task_id": task_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": task_id}


def _task_to_dict(r: DBTask) -> dict:
    return {"id": r.id, "project_id": r.project_id, "title": r.title,
            "description": r.description, "difficulty": r.difficulty, "status": r.status,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/tasks")
async def list_tasks(project_id: Optional[str] = None, status: Optional[str] = None,
                     limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    stmt = select(DBTask).order_by(DBTask.created_at.desc())
    if project_id:
        stmt = stmt.where(DBTask.project_id == project_id)
    if status:
        stmt = stmt.where(DBTask.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"tasks": [_task_to_dict(r) for r in rows]}


@app.post("/api/tasks/{task_id}/status")
async def update_task_status(task_id: str, request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    new_status = body.get("status")
    if new_status not in ("accepted", "rejected"):
        raise HTTPException(status_code=422, detail="status must be 'accepted' or 'rejected'")
    row = (await db.execute(select(DBTask).where(DBTask.id == task_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Task not found")
    row.status = new_status
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), f"task.{new_status}", row.project_id, {"task_id": task_id},
          status_code=200)
    await db.commit()
    return _task_to_dict(row)


# ---------------------------------------------------------------------------
# RSI R3 (v1.3.1): experiment plans, budget accounts, scheduler hooks.
# ---------------------------------------------------------------------------

@app.post("/api/plans")
async def create_plan(request: Request, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_session)):
    plan_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    exists = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    row = DBPlan(id=plan_id, project_id=project_id, object_id=object_id,
                created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "plan.create", project_id, {"plan_id": plan_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": plan_id}


def _plan_to_dict(r: DBPlan) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/plans")
async def list_plans(project_id: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    stmt = select(DBPlan).order_by(DBPlan.created_at.desc())
    if project_id:
        stmt = stmt.where(DBPlan.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"plans": [_plan_to_dict(r) for r in rows]}


@app.get("/api/plans/{plan_id}")
async def get_plan(plan_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBPlan).where(DBPlan.id == plan_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Plan not found")
    return _plan_to_dict(row)


# --- Budget accounts -----------------------------------------------------------

@app.post("/api/budgets")
async def create_budget(request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    budget_id = body.get("id") or _new_uuid()
    project_id = body.get("project_id")
    scope = body.get("scope")
    scope_ref = body.get("scope_ref")
    if not project_id or scope not in ("run", "lineage") or not scope_ref:
        raise HTTPException(status_code=422,
                            detail="project_id, scope ('run'|'lineage'), and scope_ref are required")
    exists = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": exists.id}
    row = DBBudget(
        id=budget_id, project_id=project_id, scope=scope, scope_ref=scope_ref,
        compute_seconds_limit=body.get("compute_seconds_limit"),
        storage_bytes_limit=body.get("storage_bytes_limit"),
        step_limit=body.get("step_limit"),
        created_by=_identity(request), created_at=utcnow_naive(), updated_at=utcnow_naive(),
    )
    db.add(row)
    _audit(db, _identity(request), "budget.set", project_id, {"budget_id": budget_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": budget_id}


def _budget_to_dict(r: DBBudget) -> dict:
    return {"id": r.id, "project_id": r.project_id, "scope": r.scope, "scope_ref": r.scope_ref,
            "compute_seconds_limit": r.compute_seconds_limit,
            "storage_bytes_limit": r.storage_bytes_limit, "step_limit": r.step_limit,
            "compute_seconds_used": r.compute_seconds_used,
            "storage_bytes_used": r.storage_bytes_used, "steps_used": r.steps_used,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


@app.get("/api/budgets/{budget_id}")
async def get_budget(budget_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBBudget).where(DBBudget.id == budget_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Budget not found")
    return _budget_to_dict(row)


@app.get("/api/budgets")
async def list_budgets(project_id: Optional[str] = None, scope_ref: Optional[str] = None,
                       limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                       db: AsyncSession = Depends(get_session)):
    stmt = select(DBBudget).order_by(DBBudget.created_at.desc())
    if project_id:
        stmt = stmt.where(DBBudget.project_id == project_id)
    if scope_ref:
        stmt = stmt.where(DBBudget.scope_ref == scope_ref)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"budgets": [_budget_to_dict(r) for r in rows]}


def _budget_exceeded_dims(row: DBBudget) -> List[str]:
    from .budget_rules import exceeded_dims

    return exceeded_dims(row.compute_seconds_used, row.compute_seconds_limit, row.storage_bytes_used,
                         row.storage_bytes_limit, row.steps_used, row.step_limit)


async def _auto_stop_runs(db: AsyncSession, row: DBBudget, dims: List[str]) -> List[str]:
    """Stops the running runs a budget covers: the one run (`scope == "run"`) or the run and all its descendants
    (`"lineage"`). Returns the ids stopped; same status/event as `POST /api/runs/{id}/stop`."""
    wanted, frontier = {row.scope_ref}, [row.scope_ref]
    if row.scope == "lineage":
        while frontier and len(wanted) < 5000:
            kids = (await db.execute(
                select(DBRun.id).where(DBRun.parent_run_id.in_(frontier), DBRun.project_id == row.project_id)
            )).scalars().all()
            frontier = [k for k in kids if k not in wanted]
            wanted.update(frontier)
    running = (await db.execute(
        select(DBRun).where(DBRun.id.in_(wanted), DBRun.project_id == row.project_id, DBRun.status == "running")
    )).scalars().all()
    reason = f"budget_exhausted: {', '.join(dims)}"
    for run in running:
        run.status, run.stop_reason = "stopped", reason
        run.completed_at = run.updated_at = utcnow_naive()
        await _emit_event(db, run.project_id, "run", {"action": "stopped", "run_id": run.id, "reason": reason})
    return [run.id for run in running]


@app.post("/api/budgets/{budget_id}/consume")
async def consume_budget(budget_id: str, request: Request, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_session)):
    """Increments usage counters (never decrements) and reports whether any limit is now
    exceeded, so the caller can react in the SAME round trip that recorded the spend,
    rather than a separate read-after-write that could race another consumer. With `auto_stop: true` an exhausted
    budget also stops the runs it covers, so a scheduler needs no second call."""
    row = (await db.execute(
        select(DBBudget).where(DBBudget.id == budget_id).with_for_update()
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Budget not found")
    row.compute_seconds_used += float(body.get("compute_seconds", 0) or 0)
    row.storage_bytes_used += int(body.get("storage_bytes", 0) or 0)
    row.steps_used += int(body.get("steps", 0) or 0)
    row.updated_at = utcnow_naive()
    exceeded = _budget_exceeded_dims(row)
    stopped = await _auto_stop_runs(db, row, exceeded) if exceeded and body.get("auto_stop") else []
    if exceeded:
        await alerts.notify(db, row.tenant_id, row.project_id, "budget",
                            f"Budget of project {row.project_id} is used up: {', '.join(exceeded)}.")
    _audit(db, _identity(request), "budget.consume", row.project_id,
          {"budget_id": budget_id, "exceeded": exceeded, "stopped_runs": stopped}, status_code=200)
    await db.commit()
    return {**_budget_to_dict(row), "exhausted": bool(exceeded), "exceeded_dims": exceeded, "stopped_runs": stopped}


# --- Scheduler hooks (todo.md D.20) --------------------------------------------

@app.post("/api/runs/{run_id}/stop")
async def stop_run(run_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                   db: AsyncSession = Depends(get_session)):
    """External stop (a scheduler, an auto-stop check) -- distinct from `/complete`/
    `/fail`: `status` becomes `"stopped"`, not `"failed"`, so a dashboard can tell
    "training genuinely failed" apart from "something outside decided to end it"."""
    r = (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    reason = (body or {}).get("reason")
    r.status = "stopped"
    r.stop_reason = reason
    r.completed_at = utcnow_naive()
    r.updated_at = r.completed_at
    await _emit_event(db, r.project_id, "run", {"action": "stopped", "run_id": run_id, "reason": reason})
    _audit(db, _identity(request), "run.stopped", r.project_id, {"run_id": run_id, "reason": reason},
          status_code=200)
    await db.commit()
    return {"status": "stopped", "id": run_id, "stop_reason": reason}


@app.get("/api/scheduler/queue")
async def scheduler_queue(project_id: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
                          db: AsyncSession = Depends(get_session)):
    """The live set of running runs a scheduler can act on -- same fields as
    `GET /api/runs` but purpose-named for "what's currently in flight"."""
    stmt = select(DBRun).where(DBRun.status == "running").order_by(DBRun.created_at.asc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"queue": [_run_to_dict(r) for r in rows]}


# ---------------------------------------------------------------------------
# RSI R4 (v1.3.1): causal graphs, strategy memory, distilled lessons, cross-run search,
# reviewer gate, critiques, shared blackboard.
# ---------------------------------------------------------------------------

@app.post("/api/causal-links")
async def create_causal_link(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    cause_type = body.get("cause_type")
    cause_ref = body.get("cause_ref")
    effect_metric = body.get("effect_metric")
    if not project_id or cause_type not in ("change_set", "commit") or not cause_ref or not effect_metric:
        raise HTTPException(status_code=422,
                            detail="project_id, cause_type ('change_set'|'commit'), "
                                   "cause_ref, and effect_metric are required")
    row = DBCausalLink(project_id=project_id, cause_type=cause_type, cause_ref=cause_ref,
                       effect_metric=effect_metric, effect_delta=body.get("effect_delta"),
                       verified=bool(body.get("verified")), created_by=_identity(request),
                       created_at=utcnow_naive())
    db.add(row)
    await db.flush()
    _audit(db, _identity(request), "causal_link.create", project_id, {"causal_link_id": row.id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": row.id}


@app.get("/api/causal-links")
async def list_causal_links(project_id: Optional[str] = None, cause_ref: Optional[str] = None,
                            limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                            db: AsyncSession = Depends(get_session)):
    stmt = select(DBCausalLink).order_by(DBCausalLink.created_at.desc())
    if project_id:
        stmt = stmt.where(DBCausalLink.project_id == project_id)
    if cause_ref:
        stmt = stmt.where(DBCausalLink.cause_ref == cause_ref)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"causal_links": [
        {"id": r.id, "project_id": r.project_id, "cause_type": r.cause_type,
         "cause_ref": r.cause_ref, "effect_metric": r.effect_metric,
         "effect_delta": r.effect_delta, "verified": r.verified, "created_by": r.created_by,
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in rows]}


# --- Strategy memory -----------------------------------------------------------

@app.post("/api/strategy")
async def create_strategy_entry(request: Request, body: Dict[str, Any] = Body(...),
                                db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    technique = body.get("technique")
    outcome = body.get("outcome")
    if not project_id or not technique or outcome not in ("worked", "failed", "inconclusive"):
        raise HTTPException(status_code=422,
                            detail="project_id, technique, and outcome "
                                   "('worked'|'failed'|'inconclusive') are required")
    entry_id = body.get("id") or _new_uuid()
    row = DBStrategyEntry(id=entry_id, project_id=project_id, technique=technique,
                          hyperparameters=body.get("hyperparameters"), data_mix=body.get("data_mix"),
                          outcome=outcome, run_ids=body.get("run_ids") or [],
                          created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "strategy.add", project_id, {"strategy_id": entry_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": entry_id}


def _strategy_to_dict(r: DBStrategyEntry) -> dict:
    return {"id": r.id, "project_id": r.project_id, "technique": r.technique,
            "hyperparameters": r.hyperparameters, "data_mix": r.data_mix,
            "outcome": r.outcome, "run_ids": r.run_ids or [], "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@app.get("/api/strategy")
async def search_strategy(project_id: Optional[str] = None, technique: Optional[str] = None,
                          outcome: Optional[str] = None, q: Optional[str] = None,
                          limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_session)):
    """`q` is a case-insensitive substring match over `technique`, `outcome` and the hyperparameter / data-mix JSON,
    without a full-text engine for what is, in practice, a small table."""
    stmt = select(DBStrategyEntry).order_by(DBStrategyEntry.created_at.desc())
    if project_id:
        stmt = stmt.where(DBStrategyEntry.project_id == project_id)
    if technique:
        stmt = stmt.where(DBStrategyEntry.technique == technique)
    if outcome:
        stmt = stmt.where(DBStrategyEntry.outcome == outcome)
    if q:
        like = f"%{_like_escape(q)}%"
        stmt = stmt.where(or_(
            DBStrategyEntry.technique.ilike(like, escape="\\"), DBStrategyEntry.outcome.ilike(like, escape="\\"),
            cast(DBStrategyEntry.hyperparameters, String).ilike(like, escape="\\"),
            cast(DBStrategyEntry.data_mix, String).ilike(like, escape="\\")))
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"entries": [_strategy_to_dict(r) for r in rows]}


# --- Distilled lessons -----------------------------------------------------------

@app.post("/api/lessons")
async def create_lessons(request: Request, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    lessons_id = body.get("id") or _new_uuid()
    row = DBLessons(id=lessons_id, project_id=project_id, object_id=object_id,
                    created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "lessons.update", project_id, {"lessons_id": lessons_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": lessons_id}


def _lessons_to_dict(r: DBLessons) -> dict:
    return {"id": r.id, "project_id": r.project_id, "object_id": r.object_id,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/lessons")
async def search_lessons(project_id: str, q: Optional[str] = None, limit: int = Query(20, ge=1, le=200),
                         request: Request = None, db: AsyncSession = Depends(get_session)):
    """Lessons versions, newest first. `q` keeps those whose document text contains it (case-insensitive); the
    documents are CAS objects, so only the newest 200 versions are read."""
    rows = (await db.execute(
        select(DBLessons).where(DBLessons.project_id == project_id)
        .order_by(DBLessons.created_at.desc()).limit(200))).scalars().all()
    tenant_id = _cas_tenant_id(request)
    needle = (q or "").lower()
    found = []
    for row in rows:
        if needle:
            text = await _read_cas_text(db, row.object_id, tenant_id) or ""
            if needle not in text.lower():
                continue
        found.append(_lessons_to_dict(row))
        if len(found) >= limit:
            break
    return {"lessons": found}


@app.get("/api/lessons/latest")
async def get_latest_lessons(project_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBLessons).where(DBLessons.project_id == project_id)
        .order_by(DBLessons.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No lessons object published for this project")
    return _lessons_to_dict(row)


@app.get("/api/lessons/{lessons_id}")
async def get_lessons(lessons_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBLessons).where(DBLessons.id == lessons_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Lessons object not found")
    return _lessons_to_dict(row)


# --- Reviewer gate + critiques (todo.md H.34/H.35) --------------------------------

async def _reviewable_target(target_type: str, target_id: str, db: AsyncSession):
    """Returns (project_id, proposer_identity) for a change_set or improver target, or
    raises 404/422. `proposer_identity` is who self-review is checked against."""
    if target_type == "change_set":
        row = (await db.execute(select(DBChangeSet).where(DBChangeSet.id == target_id))).scalar_one_or_none()
        if not row:
            raise HTTPException(status_code=404, detail="Change set not found")
        return row.project_id, row.created_by
    if target_type == "improver":
        row = await _fetch_improver(db, target_id)
        if not row:
            raise HTTPException(status_code=404, detail="Improver version not found")
        return row.project_id, row.created_by
    raise HTTPException(status_code=422, detail="target_type must be 'change_set' or 'improver'")


@app.post("/api/reviews", dependencies=[Depends(require_scope("review"))])
async def create_review(request: Request, body: Dict[str, Any] = Body(...),
                        db: AsyncSession = Depends(get_session)):
    """Requires the `review` scope. The reviewer must NOT be the target's own proposer --
    a self-review is rejected with 422, not silently accepted. `target_type` ∈
    {"change_set","improver"}: `av improver promote`'s dual gate checks reviews against
    the candidate improver id directly."""
    decision = body.get("decision")
    target_type = body.get("target_type")
    target_id = body.get("target_id")
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=422, detail="decision must be 'approve' or 'reject'")
    if not target_id:
        raise HTTPException(status_code=422, detail="target_id is required")
    project_id, proposer = await _reviewable_target(target_type, target_id, db)
    reviewer = _identity(request)
    if reviewer is not None and reviewer == proposer:
        raise HTTPException(status_code=422, detail="A target's own proposer cannot review it")
    review_id = _new_uuid()
    row = DBReview(id=review_id, project_id=project_id, target_type=target_type,
                   target_id=target_id, reviewer=reviewer, decision=decision,
                   comment=body.get("comment"), created_at=utcnow_naive())
    db.add(row)
    await _emit_event(db, project_id, "review",
                      {"action": decision, "target_type": target_type, "target_id": target_id,
                       "review_id": review_id})
    _audit(db, reviewer, f"review.{decision}", project_id,
          {"target_type": target_type, "target_id": target_id, "review_id": review_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": review_id, "decision": decision}


@app.get("/api/reviews")
async def list_reviews(target_type: Optional[str] = None, target_id: Optional[str] = None,
                       limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                       db: AsyncSession = Depends(get_session)):
    stmt = select(DBReview).order_by(DBReview.created_at.desc())
    if target_type:
        stmt = stmt.where(DBReview.target_type == target_type)
    if target_id:
        stmt = stmt.where(DBReview.target_id == target_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"reviews": [
        {"id": r.id, "target_type": r.target_type, "target_id": r.target_id,
         "reviewer": r.reviewer, "decision": r.decision, "comment": r.comment,
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in rows]}


@app.post("/api/critiques")
async def create_critique(request: Request, body: Dict[str, Any] = Body(...),
                          db: AsyncSession = Depends(get_session)):
    objection = body.get("objection")
    target_type = body.get("target_type")
    target_id = body.get("target_id")
    if not objection:
        raise HTTPException(status_code=422, detail="objection is required")
    project_id, _proposer = await _reviewable_target(target_type, target_id, db)
    critique_id = _new_uuid()
    now = utcnow_naive()
    row = DBCritique(id=critique_id, project_id=project_id, target_type=target_type,
                     target_id=target_id, author=_identity(request), objection=objection,
                     status="open", created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "review",
                      {"action": "critiqued", "target_type": target_type, "target_id": target_id,
                       "critique_id": critique_id})
    _audit(db, _identity(request), "critique.raise", project_id,
          {"target_type": target_type, "target_id": target_id, "critique_id": critique_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": critique_id}


def _critique_to_dict(r: DBCritique) -> dict:
    return {"id": r.id, "target_type": r.target_type, "target_id": r.target_id,
            "author": r.author, "objection": r.objection, "status": r.status,
            "resolution": r.resolution,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/critiques")
async def list_critiques(target_type: Optional[str] = None, target_id: Optional[str] = None,
                         status: Optional[str] = None, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                         db: AsyncSession = Depends(get_session)):
    stmt = select(DBCritique).order_by(DBCritique.created_at.desc())
    if target_type:
        stmt = stmt.where(DBCritique.target_type == target_type)
    if target_id:
        stmt = stmt.where(DBCritique.target_id == target_id)
    if status:
        stmt = stmt.where(DBCritique.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"critiques": [_critique_to_dict(r) for r in rows]}


async def _set_critique_status(critique_id: str, new_status: str, request: Request,
                               body: dict, db: AsyncSession):
    row = (await db.execute(select(DBCritique).where(DBCritique.id == critique_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Critique not found")
    if row.status != "open":
        raise HTTPException(status_code=409, detail=f"Critique is already '{row.status}'")
    row.status = new_status
    row.resolution = body.get("resolution")
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), f"critique.{new_status}", row.project_id,
          {"critique_id": critique_id}, status_code=200)
    await db.commit()
    return _critique_to_dict(row)


@app.post("/api/critiques/{critique_id}/resolve")
async def resolve_critique(critique_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                           db: AsyncSession = Depends(get_session)):
    return await _set_critique_status(critique_id, "resolved", request, body, db)


@app.post("/api/critiques/{critique_id}/waive", dependencies=[Depends(require_scope("review"))])
async def waive_critique(critique_id: str, request: Request, body: Dict[str, Any] = Body(default={}),
                         db: AsyncSession = Depends(get_session)):
    """Waiving (as opposed to resolving) means the objection stands but is deliberately
    overridden -- requires the `review` scope, and is audited like every mutation."""
    return await _set_critique_status(critique_id, "waived", request, body, db)


# --- Shared blackboard (todo.md H.36) ----------------------------------------------

@app.post("/api/blackboard")
async def post_blackboard_entry(request: Request, body: Dict[str, Any] = Body(...),
                                db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    claim = body.get("claim")
    if not project_id or not claim:
        raise HTTPException(status_code=422, detail="project_id and claim are required")
    entry_id = _new_uuid()
    now = utcnow_naive()
    row = DBBlackboardEntry(id=entry_id, project_id=project_id, claim=claim,
                            author=_identity(request), evidence=body.get("evidence") or [],
                            status="open", created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "blackboard", {"action": "posted", "entry_id": entry_id})
    _audit(db, _identity(request), "blackboard.post", project_id, {"entry_id": entry_id},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": entry_id}


def _blackboard_to_dict(r: DBBlackboardEntry) -> dict:
    return {"id": r.id, "project_id": r.project_id, "claim": r.claim, "author": r.author,
            "evidence": r.evidence or [], "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/blackboard")
async def list_blackboard(project_id: Optional[str] = None, status: Optional[str] = None,
                          limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                          db: AsyncSession = Depends(get_session)):
    stmt = select(DBBlackboardEntry).order_by(DBBlackboardEntry.created_at.desc())
    if project_id:
        stmt = stmt.where(DBBlackboardEntry.project_id == project_id)
    if status:
        stmt = stmt.where(DBBlackboardEntry.status == status)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"entries": [_blackboard_to_dict(r) for r in rows]}


@app.post("/api/blackboard/{entry_id}/resolve")
async def resolve_blackboard_entry(entry_id: str, request: Request,
                                   db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBBlackboardEntry).where(DBBlackboardEntry.id == entry_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Blackboard entry not found")
    row.status = "resolved"
    row.updated_at = utcnow_naive()
    _audit(db, _identity(request), "blackboard.resolve", row.project_id, {"entry_id": entry_id},
          status_code=200)
    await db.commit()
    return _blackboard_to_dict(row)


# --- Cross-run search (todo.md E.24) ------------------------------------------------

@app.get("/api/search/runs")
async def search_runs(project_id: Optional[str] = None, metric: str = "",
                      direction: str = "up", min_delta: float = 0.0, limit: int = Query(50, ge=1, le=500),
                      db: AsyncSession = Depends(get_session)):
    """A structured predicate: runs whose `metric` moved `direction` by at least
    `min_delta` relative to their PARENT run's latest value for that metric.
    Deterministic, no LLM, no external index -- a bounded scan plus one parent lookup each."""
    if not metric:
        raise HTTPException(status_code=422, detail="metric is required")
    if direction not in ("up", "down"):
        raise HTTPException(status_code=422, detail="direction must be 'up' or 'down'")
    stmt = select(DBRun).order_by(DBRun.created_at.desc())
    if project_id:
        stmt = stmt.where(DBRun.project_id == project_id)
    rows = (await db.execute(stmt.limit(500))).scalars().all()  # bounded scan window

    matches = []
    for r in rows:
        val = (r.metrics_summary or {}).get(metric)
        if not isinstance(val, (int, float)) or not r.parent_run_id:
            continue
        parent = await _fetch_run(db, r.parent_run_id)
        if not parent:
            continue
        parent_val = (parent.metrics_summary or {}).get(metric)
        if not isinstance(parent_val, (int, float)):
            continue
        delta = val - parent_val
        if (direction == "up" and delta >= min_delta) or (direction == "down" and -delta >= min_delta):
            matches.append({"run_id": r.id, "parent_run_id": r.parent_run_id, "metric": metric,
                            "value": val, "parent_value": parent_val, "delta": delta})
        if len(matches) >= limit:
            break
    return {"matches": matches}


# ---------------------------------------------------------------------------
# RSI R5 (v1.3.1): sandbox jobs, tool manifests, action logs.
# ---------------------------------------------------------------------------

@app.post("/api/sandbox/jobs", dependencies=[Depends(require_scope("improver:write"))])
async def create_sandbox_job(request: Request, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_session)):
    """Records a job submission -- the driver itself already started (or ran) the real
    job by the time this is called; this is the index/audit row, not the execution."""
    job_id = body.get("id")
    project_id = body.get("project_id")
    driver = body.get("driver")
    if not job_id or not project_id or driver not in ("local", "docker", "kubernetes", "slurm"):
        raise HTTPException(status_code=422,
                            detail="id, project_id, and a valid driver are required")
    exists = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if exists:
        return {"status": "exists", "id": job_id}
    now = utcnow_naive()
    row = DBSandboxJob(id=job_id, project_id=project_id, improver_id=body.get("improver_id"),
                       driver=driver, state=body.get("state", "pending"),
                       command=body.get("command"), created_by=_identity(request),
                       created_at=now, updated_at=now)
    db.add(row)
    await _emit_event(db, project_id, "sandbox",
                      {"action": "submitted", "job_id": job_id, "driver": driver})
    _audit(db, _identity(request), "sandbox.submit", project_id, {"job_id": job_id, "driver": driver},
          status_code=201)
    await db.commit()
    return {"status": "created", "id": job_id}


def _sandbox_job_to_dict(r: DBSandboxJob) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "driver": r.driver, "state": r.state, "exit_code": r.exit_code,
            "command": r.command, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.post("/api/sandbox/jobs/{job_id}/status", dependencies=[Depends(require_scope("improver:write"))])
async def update_sandbox_job_status(job_id: str, request: Request, body: Dict[str, Any] = Body(...),
                                    db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    new_state = body.get("state")
    if new_state not in ("pending", "running", "succeeded", "failed", "cancelled"):
        raise HTTPException(status_code=422, detail="invalid state")
    row.state = new_state
    row.exit_code = body.get("exit_code")
    row.updated_at = utcnow_naive()
    if new_state in ("succeeded", "failed", "cancelled"):
        await _emit_event(db, row.project_id, "sandbox",
                          {"action": new_state, "job_id": job_id})
    _audit(db, _identity(request), "sandbox.status", row.project_id,
          {"job_id": job_id, "state": new_state}, status_code=200)
    await db.commit()
    return _sandbox_job_to_dict(row)


@app.get("/api/sandbox/jobs/{job_id}")
async def get_sandbox_job(job_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    return _sandbox_job_to_dict(row)


@app.get("/api/sandbox/jobs")
async def list_sandbox_jobs(project_id: Optional[str] = None, state: Optional[str] = None,
                            limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_session)):
    stmt = select(DBSandboxJob).order_by(DBSandboxJob.created_at.desc())
    if project_id:
        stmt = stmt.where(DBSandboxJob.project_id == project_id)
    if state:
        stmt = stmt.where(DBSandboxJob.state == state)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return {"jobs": [_sandbox_job_to_dict(r) for r in rows]}


@app.post("/api/sandbox/jobs/{job_id}/cancel", dependencies=[Depends(require_scope("improver:write"))])
async def cancel_sandbox_job_record(job_id: str, request: Request,
                                    db: AsyncSession = Depends(get_session)):
    """Records that a cancellation was requested/performed -- the actual cancel() call
    happens client-side before this is called; same split as job creation above."""
    row = (await db.execute(select(DBSandboxJob).where(DBSandboxJob.id == job_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    row.state = "cancelled"
    row.updated_at = utcnow_naive()
    await _emit_event(db, row.project_id, "sandbox", {"action": "cancelled", "job_id": job_id})
    _audit(db, _identity(request), "sandbox.cancel", row.project_id, {"job_id": job_id}, status_code=200)
    await db.commit()
    return _sandbox_job_to_dict(row)


# --- Tool permission manifests -------------------------------------------------

@app.post("/api/tool-manifests", dependencies=[Depends(require_scope("improver:write"))])
async def create_tool_manifest(request: Request, body: Dict[str, Any] = Body(...),
                               db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    improver_id = body.get("improver_id")
    if not project_id or not improver_id:
        raise HTTPException(status_code=422, detail="project_id and improver_id are required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    manifest_id = body.get("id") or _new_uuid()
    row = DBToolManifest(id=manifest_id, project_id=project_id, improver_id=improver_id,
                         object_id=object_id, created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "tools.manifest_set", project_id,
          {"manifest_id": manifest_id, "improver_id": improver_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": manifest_id}


def _tool_manifest_to_dict(r: DBToolManifest) -> dict:
    return {"id": r.id, "project_id": r.project_id, "improver_id": r.improver_id,
            "object_id": r.object_id, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/tool-manifests/latest")
async def get_latest_tool_manifest(project_id: str, improver_id: str,
                                   db: AsyncSession = Depends(get_session)):
    row = (await db.execute(
        select(DBToolManifest)
        .where(DBToolManifest.project_id == project_id, DBToolManifest.improver_id == improver_id)
        .order_by(DBToolManifest.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No tool manifest published for this improver version")
    return _tool_manifest_to_dict(row)


@app.get("/api/tool-manifests/{manifest_id}")
async def get_tool_manifest(manifest_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBToolManifest).where(DBToolManifest.id == manifest_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Tool manifest not found")
    return _tool_manifest_to_dict(row)


# --- Action logs (deterministic replay, todo.md G.31) --------------------------

@app.post("/api/action-logs")
async def create_action_log(request: Request, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_session)):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=422, detail="project_id is required")
    object_id = _require_uploaded_object_id("object_id", body.get("object_id"))
    if not await _object_exists(db, object_id, _cas_tenant_id(request)):
        raise HTTPException(status_code=422,
                            detail="object_id must reference an already-uploaded object")
    log_id = body.get("id") or _new_uuid()
    row = DBActionLog(id=log_id, project_id=project_id, run_id=body.get("run_id"),
                      object_id=object_id, created_by=_identity(request), created_at=utcnow_naive())
    db.add(row)
    _audit(db, _identity(request), "action_log.publish", project_id,
          {"action_log_id": log_id, "run_id": row.run_id}, status_code=201)
    await db.commit()
    return {"status": "created", "id": log_id}


def _action_log_to_dict(r: DBActionLog) -> dict:
    return {"id": r.id, "project_id": r.project_id, "run_id": r.run_id,
            "object_id": r.object_id, "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None}


@app.get("/api/action-logs/{log_id}")
async def get_action_log(log_id: str, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBActionLog).where(DBActionLog.id == log_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Action log not found")
    return _action_log_to_dict(row)


@app.get("/api/action-logs")
async def list_action_logs(project_id: Optional[str] = None, run_id: Optional[str] = None,
                           limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                           db: AsyncSession = Depends(get_session)):
    stmt = select(DBActionLog).order_by(DBActionLog.created_at.desc())
    if project_id:
        stmt = stmt.where(DBActionLog.project_id == project_id)
    if run_id:
        stmt = stmt.where(DBActionLog.run_id == run_id)
    rows = (await db.execute(stmt.limit(limit).offset(offset))).scalars().all()
    return {"action_logs": [_action_log_to_dict(r) for r in rows]}


def _parse_iso_dt(value: str, field: str) -> datetime:
    """ISO-8601 audit filter parsing; invalid input is a 422, never a silent match-all."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail=f"Invalid {field} timestamp: {value!r}")
    # Naive UTC storage throughout the schema (see utcnow_naive) — normalize aware inputs.
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _encode_id_cursor(row_id: int) -> str:
    import base64

    return base64.urlsafe_b64encode(f"id:{row_id}".encode()).decode().rstrip("=")


def _decode_id_cursor(cursor: str) -> int:
    import base64

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        if not raw.startswith("id:"):
            raise ValueError
        return int(raw[3:])
    except Exception:
        raise HTTPException(status_code=422, detail=f"Invalid cursor: {cursor!r}")


def _apply_audit_filters(stmt, *, project_id, action, action_prefix, username,
                          status_code, outcome, since, until):
    """Shared WHERE-clause builder for the list and export endpoints — kept as one
    function so the two routes can never drift on what a given filter set matches."""
    if project_id:
        stmt = stmt.where(DBAuditLog.project_id == project_id)
    if action:
        stmt = stmt.where(DBAuditLog.action == action)
    if action_prefix:
        # Escape SQL LIKE wildcards in the user-supplied prefix itself, then append ours.
        escaped = action_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(DBAuditLog.action.like(f"{escaped}%", escape="\\"))
    if username:
        stmt = stmt.where(DBAuditLog.username == username)
    if status_code is not None:
        stmt = stmt.where(DBAuditLog.status_code == status_code)
    if outcome:
        if outcome not in ("ok", "error"):
            raise HTTPException(status_code=422, detail=f"Invalid outcome: {outcome!r} (want 'ok' or 'error')")
        if outcome == "ok":
            stmt = stmt.where(DBAuditLog.status_code.is_not(None), DBAuditLog.status_code < 400)
        else:
            stmt = stmt.where(DBAuditLog.status_code.is_not(None), DBAuditLog.status_code >= 400)
    if since:
        stmt = stmt.where(DBAuditLog.ts >= _parse_iso_dt(since, "since"))
    if until:
        stmt = stmt.where(DBAuditLog.ts <= _parse_iso_dt(until, "until"))
    return stmt


def _audit_row_dict(a: "DBAuditLog") -> dict:
    return {"id": a.id, "ts": a.ts.isoformat() if a.ts else None, "username": a.username,
            "action": a.action, "project_id": a.project_id, "details": a.details,
            "status_code": a.status_code,
            # Exported/listed alongside everything else so an offline `av audit verify
            # --export` has what it needs without a second round trip.
            "chain_hash": a.chain_hash, "signature": a.signature,
            **({"pruned_prev": a.pruned_prev} if a.pruned_prev else {})}


@app.get("/api/admin/audit", dependencies=[Depends(require_scope("admin"))])
async def get_audit_log(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: Optional[str] = None,
    project_id: Optional[str] = None,
    action: Optional[str] = None,
    action_prefix: Optional[str] = None,
    username: Optional[str] = None,
    status_code: Optional[int] = None,
    outcome: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Trust surface: recent mutating-call trail with outcome capture. Filters: action
    (exact), action_prefix (route family), project_id, username, status_code, outcome
    ("ok"/"error"), since/until (ISO-8601). Pagination: `offset` (legacy) OR `cursor`
    (stable under concurrent inserts, unlike offset-N which can skip/repeat rows) --
    passing both is a 422."""
    if cursor and offset:
        raise HTTPException(status_code=422, detail="Pass either `cursor` or `offset`, not both.")
    stmt = _apply_audit_filters(
        select(DBAuditLog), project_id=project_id, action=action, action_prefix=action_prefix,
        username=username, status_code=status_code, outcome=outcome, since=since, until=until,
    )
    count_stmt = _apply_audit_filters(
        select(func.count()).select_from(DBAuditLog), project_id=project_id, action=action,
        action_prefix=action_prefix, username=username, status_code=status_code,
        outcome=outcome, since=since, until=until,
    )
    total = (await db.execute(count_stmt)).scalar_one()
    if cursor:
        stmt = stmt.where(DBAuditLog.id < _decode_id_cursor(cursor))
        rows = (await db.execute(stmt.order_by(DBAuditLog.id.desc()).limit(limit))).scalars().all()
    else:
        rows = (await db.execute(
            stmt.order_by(DBAuditLog.id.desc()).limit(limit).offset(offset)
        )).scalars().all()
    next_cursor = _encode_id_cursor(rows[-1].id) if len(rows) == limit else None
    return {"entries": [_audit_row_dict(a) for a in rows], "total": total,
            "limit": limit, "offset": offset, "next_cursor": next_cursor}


@app.get("/api/admin/audit/export", dependencies=[Depends(require_scope("admin"))])
async def export_audit_log(
    request: Request,
    format: str = Query("jsonl", pattern="^(jsonl|csv)$"),
    project_id: Optional[str] = None,
    action: Optional[str] = None,
    action_prefix: Optional[str] = None,
    username: Optional[str] = None,
    status_code: Optional[int] = None,
    outcome: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Streams the FILTERED set (same filters as the list endpoint, no pagination) as
    jsonl or csv for compliance export. Ordered oldest-first (unlike the list endpoint)
    so the file reads as a natural timeline top to bottom.

    V1.6.3: a real stream -- rows are fetched with `yield_per` and written to the
    response as they arrive, so a multi-year audit trail never exists as one string in
    the server process. The generator opens its OWN session: the request-scoped one can
    be torn down before a streamed body finishes, depending on the FastAPI version."""
    import csv
    import io
    import json as _json

    await entitlements.require_feature(db, _effective_tenant_id(request), "audit_export")
    stmt = _apply_audit_filters(
        select(DBAuditLog), project_id=project_id, action=action, action_prefix=action_prefix,
        username=username, status_code=status_code, outcome=outcome, since=since, until=until,
    ).order_by(DBAuditLog.id.asc()).execution_options(yield_per=500)
    tenant_id = db.info.get("tenant_id")
    fieldnames = ["id", "ts", "username", "action", "project_id", "details",
                  "status_code", "chain_hash", "signature", "pruned_prev"]

    async def _rows():
        async with async_session_factory() as session:
            session.info["tenant_id"] = tenant_id
            result = await session.stream(stmt)
            async for a in result.scalars():
                yield a

    async def _jsonl():
        async for a in _rows():
            yield _json.dumps(_audit_row_dict(a)) + "\n"

    async def _csv():
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        yield buf.getvalue()
        async for a in _rows():
            buf.seek(0)
            buf.truncate()
            d = _audit_row_dict(a)
            d["details"] = _json.dumps(d["details"]) if d["details"] is not None else ""
            writer.writerow(d)
            yield buf.getvalue()

    if format == "jsonl":
        body, media_type, filename = _jsonl(), "application/x-ndjson", "audit-export.jsonl"
    else:
        body, media_type, filename = _csv(), "text/csv", "audit-export.csv"

    return StreamingResponse(
        body, media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/api/admin/audit", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def prune_audit_log(request: Request, before_days: int = Query(AUDIT_RETENTION_DAYS, ge=0),
                          dry_run: bool = Query(False),
                          db: AsyncSession = Depends(get_system_session)):
    """Manual audit-trail pruning; the same window is swept automatically during GC.
    dry_run=true reports the count that WOULD be deleted without touching anything --
    no audit row is written for a dry run either."""
    cutoff = utcnow_naive() - timedelta(days=max(before_days, 0))
    removable = (DBAuditLog.ts < cutoff, *holds.removable_audit(await holds.held_pairs(db)))
    if dry_run:
        count = (await db.execute(select(func.count()).select_from(DBAuditLog).where(*removable))).scalar_one()
        return {"deleted": 0, "would_delete": count, "dry_run": True}
    await holds.refuse_if_held(db, _principal(request).tenant_id or DEFAULT_TENANT_ID, None, "audit.prune",
                               _identity(request) or "anonymous")
    deleted = await gc_run.prune_audit(db, *removable)
    await db.commit()
    _audit(db, _identity(request), "audit.prune", None,
           {"deleted": deleted, "before_days": before_days}, status_code=200)
    await db.commit()
    return {"deleted": deleted, "dry_run": False}


@app.get("/api/admin/audit/verify", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def verify_audit_chain(
    since_id: int = Query(0, ge=0),
    limit: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_session),
):
    """Walks the hash chain from `since_id` (exclusive) forward, recomputing each row's
    chain_hash and comparing against the stored value -- the FIRST mismatch is reported
    as a break. Also reports how many rows carry a signature and whether it verifies
    against this server's OWN public key -- a self-consistency check, not independent
    third-party verification (that's what `av audit verify` is for)."""
    from av_core.audit_chain import compute_chain_hash

    prev_hash = None
    if since_id:
        prev_row = (await db.execute(
            select(DBAuditLog.chain_hash).where(DBAuditLog.id == since_id)
        )).first()
        if prev_row is None:
            raise HTTPException(status_code=404, detail=f"no audit row with id {since_id}")
        prev_hash = prev_row[0]

    stmt = select(DBAuditLog).where(DBAuditLog.id > since_id).order_by(DBAuditLog.id.asc())
    if limit:
        stmt = stmt.limit(limit)
    # limit=0 means "the whole chain": walked as a server-side cursor (V1.6.3), never
    # materialized -- the chain check is strictly sequential anyway.
    result = await db.stream(stmt.execution_options(yield_per=500))

    signature_checks = {"verified": 0, "failed": 0, "absent": 0}
    pub_key = audit_signing.public_key_hex()
    checked = 0
    last_id = None
    try:
        async for row in result.scalars():
            last_id = row.id
            prev_hash = row.pruned_prev or prev_hash
            expected = compute_chain_hash(
                prev_hash, row.ts, row.username, row.action, row.project_id,
                row.status_code, row.details,
            )
            if expected != row.chain_hash:
                return {
                    "ok": False, "broken_at_id": row.id, "checked": checked,
                    "signature_checks": signature_checks,
                }
            if row.signature:
                if pub_key and audit_signing.verify(row.chain_hash, row.signature, pub_key):
                    signature_checks["verified"] += 1
                else:
                    signature_checks["failed"] += 1
            else:
                signature_checks["absent"] += 1
            prev_hash = row.chain_hash
            checked += 1
    finally:
        # The early return above would otherwise abandon the server-side cursor until the
        # session closes; release it (and its connection) deterministically.
        await result.close()

    return {
        "ok": True, "checked": checked,
        "last_id": last_id if last_id is not None else (since_id or None),
        "signature_checks": signature_checks,
    }


@app.get("/api/admin/audit/anchor", dependencies=[Depends(require_scope("admin"))])
async def audit_anchor(at_id: int = Query(0, ge=0), db: AsyncSession = Depends(get_session)):
    """The chain hash of audit row `at_id`, or of the newest row when omitted. An operator stores these outside the
    database (`av audit anchor`); any later rewrite of an anchored row changes its hash and no longer matches."""
    if at_id:
        row = (await db.execute(select(DBAuditLog.id, DBAuditLog.chain_hash).where(DBAuditLog.id == at_id))).first()
    else:
        row = (await db.execute(
            select(DBAuditLog.id, DBAuditLog.chain_hash).order_by(DBAuditLog.id.desc()).limit(1))).first()
    lowest = (await db.execute(select(func.min(DBAuditLog.id)))).scalar()
    return {"id": row[0] if row else None, "chain_hash": row[1] if row else None, "min_id": lowest}


@app.get("/api/admin/audit/public-key", dependencies=[Depends(require_scope("admin"))])
async def audit_signing_public_key():
    """The server's audit-signing public key, hex-encoded -- what an external verifier
    checks signatures against. 404 when AV_AUDIT_SIGNING_KEY_PATH isn't configured."""
    key = audit_signing.public_key_hex()
    if key is None:
        raise HTTPException(status_code=404, detail="audit signing is not configured on this server")
    return {"public_key": key}


# --- webhook management ------------------------------------------------------

class WebhookCreate(BaseModel):
    url: str
    secret: str
    project_id: Optional[str] = None
    kinds: Optional[List[str]] = None


@app.post("/api/webhooks")
async def create_webhook(request: Request, wh: WebhookCreate,
                         db: AsyncSession = Depends(get_session)):
    if not wh.url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="url must be http(s)")
    if edition.block_private_urls():
        try:
            await asyncio.to_thread(netguard.check_url, wh.url)
        except netguard.BlockedURL as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    row = DBWebhook(url=wh.url, secret=encrypt_value(wh.secret), project_id=wh.project_id, kinds=wh.kinds)
    db.add(row)
    _audit(db, _identity(request), "webhook.create", wh.project_id, {"webhook_id": row.id, "url": wh.url}, status_code=201)
    await db.commit()
    return {"id": row.id, "url": wh.url, "active": True}


@app.get("/api/webhooks")
async def list_webhooks(limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                        db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(
        select(DBWebhook).order_by(DBWebhook.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {"webhooks": [
        {"id": w.id, "url": w.url, "project_id": w.project_id,
         "kinds": w.kinds, "active": w.active,
         "secret": ("***" if w.secret.startswith(VALUE_PREFIX) else w.secret[:3] + "…") if w.secret else None,
         # v1.2.5 per-webhook health — "is this currently healthy?" without joining
         # webhook_deliveries.
         "last_success_at": w.last_success_at.isoformat() if w.last_success_at else None,
         "last_failure_at": w.last_failure_at.isoformat() if w.last_failure_at else None,
         "consecutive_failures": w.consecutive_failures or 0,
         "disabled_reason": w.disabled_reason}
        for w in rows if w.kinds != alerts.HOOK_KINDS
    ]}


@app.post("/api/webhooks/{webhook_id}/enable")
async def enable_webhook(webhook_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Re-enables a webhook -- the explicit counterpart to auto-disable. Clears the
    failure streak so it starts from a clean slate."""
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    row.active = True
    row.disabled_reason = None
    row.consecutive_failures = 0
    _audit(db, _identity(request), "webhook.enable", row.project_id, {"webhook_id": webhook_id},
           status_code=200)
    await db.commit()
    return {"status": "enabled"}


@app.delete("/api/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str, request: Request,
                         db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    await db.execute(delete(DBWebhookDelivery).where(DBWebhookDelivery.webhook_id == webhook_id))
    await db.execute(delete(DBWebhook).where(DBWebhook.id == webhook_id))
    _audit(db, _identity(request), "webhook.delete", row.project_id, {"webhook_id": webhook_id}, status_code=200)
    await db.commit()
    return {"status": "deleted"}


@app.post("/api/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(DBWebhook).where(DBWebhook.id == webhook_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Webhook not found")
    await _deliver_webhooks(db, [row], {"id": -1, "kind": "webhook_test",
                                    "project_id": row.project_id, "payload": {"ping": True}})
    _audit(db, _identity(request), "webhook.test", row.project_id, {"webhook_id": webhook_id},
           status_code=200)
    await db.commit()
    return {"status": "delivered"}


# --- webhook delivery observability (v1.2.2) ----------------------------------

def _delivery_row_dict(d: "DBWebhookDelivery") -> dict:
    return {"id": d.id, "webhook_id": d.webhook_id, "event_id": d.event_id,
            "event_kind": d.event_kind, "project_id": d.project_id,
            "attempt": d.attempt, "status": d.status,
            "response_code": d.response_code, "last_error": d.last_error,
            "next_retry_at": d.next_retry_at.isoformat() if d.next_retry_at else None,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None}


@app.get("/api/admin/webhook-deliveries", dependencies=[Depends(require_scope("admin"))])
async def list_webhook_deliveries(
    status: Optional[str] = None,
    webhook_id: Optional[str] = None,
    event_kind: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: Optional[str] = None,
    db: AsyncSession = Depends(get_session),
):
    """Delivery-ledger observability: attempts, outcomes, retry schedule, dead-letters.
    Supports `event_kind`, `since`/`until` filters, and `cursor` pagination (same
    opaque-id scheme as /api/admin/audit)."""
    if cursor and offset:
        raise HTTPException(status_code=422, detail="Pass either `cursor` or `offset`, not both.")
    stmt = select(DBWebhookDelivery)
    count_stmt = select(func.count()).select_from(DBWebhookDelivery)
    for col, val in (
        (DBWebhookDelivery.status, status),
        (DBWebhookDelivery.webhook_id, webhook_id),
        (DBWebhookDelivery.event_kind, event_kind),
    ):
        if val:
            stmt = stmt.where(col == val)
            count_stmt = count_stmt.where(col == val)
    if since:
        cutoff = _parse_iso_dt(since, "since")
        stmt = stmt.where(DBWebhookDelivery.created_at >= cutoff)
        count_stmt = count_stmt.where(DBWebhookDelivery.created_at >= cutoff)
    if until:
        cutoff = _parse_iso_dt(until, "until")
        stmt = stmt.where(DBWebhookDelivery.created_at <= cutoff)
        count_stmt = count_stmt.where(DBWebhookDelivery.created_at <= cutoff)
    total = (await db.execute(count_stmt)).scalar_one()
    if cursor:
        stmt = stmt.where(DBWebhookDelivery.id < _decode_id_cursor(cursor))
        rows = (await db.execute(stmt.order_by(DBWebhookDelivery.id.desc()).limit(limit))).scalars().all()
    else:
        rows = (await db.execute(
            stmt.order_by(DBWebhookDelivery.id.desc()).limit(limit).offset(offset)
        )).scalars().all()
    next_cursor = _encode_id_cursor(rows[-1].id) if len(rows) == limit else None
    return {"deliveries": [_delivery_row_dict(d) for d in rows], "total": total,
            "limit": limit, "offset": offset, "next_cursor": next_cursor}


@app.post("/api/admin/webhook-deliveries/{delivery_id}/replay",
          dependencies=[Depends(require_scope("admin"))])
async def replay_webhook_delivery(delivery_id: int, request: Request,
                                  db: AsyncSession = Depends(get_session)):
    """Re-queues one failed/dead delivery for immediate retry -- the counterpart to
    waiting for the interval worker (which never touches a dead row again on its own).
    Resets the attempt counter to the full AV_WEBHOOK_MAX_ATTEMPTS budget."""
    row = (await db.execute(
        select(DBWebhookDelivery).where(DBWebhookDelivery.id == delivery_id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Delivery not found")
    if row.status in ("delivered", "pending"):
        raise HTTPException(status_code=409,
                            detail=f"Delivery {delivery_id} is '{row.status}' — only "
                                   "'failed'/'dead' deliveries can be replayed.")
    row.status = "pending"
    row.attempt = 0
    row.last_error = None
    row.next_retry_at = utcnow_naive()
    _audit(db, _identity(request), "webhook.delivery_replay", row.project_id,
           {"delivery_id": delivery_id, "webhook_id": row.webhook_id}, status_code=200)
    await db.commit()
    return {"status": "queued", "delivery": _delivery_row_dict(row)}


@app.delete("/api/admin/webhook-deliveries", dependencies=[Depends(require_scope("admin"))])
async def purge_webhook_deliveries(request: Request, status: str = Query(..., pattern="^(failed|dead)$"),
                                   webhook_id: str | None = None, db: AsyncSession = Depends(get_session)):
    """Deletes failed or dead ledger rows (never pending or delivered ones), optionally for one webhook."""
    stmt = delete(DBWebhookDelivery).where(DBWebhookDelivery.status == status)
    if webhook_id:
        stmt = stmt.where(DBWebhookDelivery.webhook_id == webhook_id)
    result = await db.execute(stmt)
    _audit(db, _identity(request), "webhook.delivery_purge", None,
           {"status": status, "webhook_id": webhook_id, "deleted": result.rowcount}, status_code=200)
    await db.commit()
    return {"deleted": result.rowcount, "status": status}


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


@app.post("/api/tokens", dependencies=[Depends(require_scope("token:write"))])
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


@app.get("/api/tokens", dependencies=[Depends(require_scope("token:write"))])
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


@app.post("/api/tokens/{token_id}/revoke", dependencies=[Depends(require_scope("token:write"))])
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


@app.post("/api/tenants", dependencies=[Depends(require_scope("admin")),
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


@app.get("/api/tenants/me")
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


@app.get("/api/tenants", dependencies=[Depends(require_scope("admin")),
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


@app.get("/api/tenants/{tenant_ref}", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_tenant(tenant_ref: str, db: AsyncSession = Depends(get_session)):
    return _tenant_row_dict(await _tenant_by_ref(db, tenant_ref))


@app.patch("/api/tenants/{tenant_ref}", dependencies=[Depends(require_scope("admin")),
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


@app.get("/api/tenants/{tenant_ref}/entitlements", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_entitlements(tenant_ref: str, db: AsyncSession = Depends(get_session)):
    row = await _tenant_by_ref(db, tenant_ref)
    return {"tenant_id": row.id, "slug": row.slug, "entitlements": entitlements.of(row.settings),
            "known_features": list(entitlements.FEATURES), "plans": sorted(entitlements.PLANS)}


@app.put("/api/tenants/{tenant_ref}/entitlements", dependencies=[Depends(require_scope("admin")),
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


@app.post("/api/tenants/{tenant_ref}/suspend", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def suspend_tenant(tenant_ref: str, request: Request, db: AsyncSession = Depends(get_session)):
    """Every credential of the tenant then answers 403 `tenant_denied` until `resume`."""
    return await _set_tenant_status(db, request, tenant_ref, "suspended")


@app.post("/api/tenants/{tenant_ref}/resume", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("admin"))])
async def resume_tenant(tenant_ref: str, request: Request, db: AsyncSession = Depends(get_session)):
    return await _set_tenant_status(db, request, tenant_ref, "active")


def _user_row_dict(row: DBUser) -> dict:
    return {"id": row.id, "username": row.username, "email": row.email,
            "display_name": row.display_name, "status": row.status, "source": row.source,
            "external_id": row.external_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "last_login_at": row.last_login_at.isoformat() if row.last_login_at else None}


@app.post("/api/users", dependencies=[Depends(require_scope("user:write"))])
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


@app.get("/api/users", dependencies=[Depends(require_scope("user:write"))])
async def list_users(request: Request, limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
                     db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBUser).where(DBUser.tenant_id == tenant_id, DBUser.deleted_at.is_(None))
        .order_by(DBUser.created_at.desc()).limit(limit).offset(offset)
    )).scalars().all()
    return {"users": [_user_row_dict(r) for r in rows]}


@app.post("/api/users/{user_id}/suspend", dependencies=[Depends(require_scope("user:write"))])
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
    from .models import DBSession as _DBSession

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


@app.get("/api/users/{user_id}", dependencies=[Depends(require_scope("user:write"))])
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


@app.delete("/api/users/{user_id}", dependencies=[Depends(require_scope("user:write"))])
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
    from .models import DBSession as _DBSession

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


@app.get("/api/roles")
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


@app.get("/api/roles/{role_ref}")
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


@app.post("/api/roles", dependencies=[Depends(require_scope("user:write"))])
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


@app.post("/api/role-bindings", dependencies=[Depends(require_scope("user:write"))])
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


@app.get("/api/role-bindings", dependencies=[Depends(require_scope("user:write"))])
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


@app.post("/api/role-bindings/{binding_id}/revoke", dependencies=[Depends(require_scope("user:write"))])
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


@app.get("/api/auth/whoami")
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


# ---------------------------------------------------------------------------
# v1.3.3 — SSO providers. CRUD only here; the actual OIDC/SAML protocol handlers live in
# `sso_oidc.py`/`sso_saml.py`, mounted below, since they need the optional `[sso]`/`[saml]`
# extras this file itself must never require.
# ---------------------------------------------------------------------------

@app.post("/api/sso-providers", dependencies=[Depends(require_scope("admin"))])
async def create_sso_provider(request: Request, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_session)):
    from .sso_crypto import SecretsUnavailable, encrypt_config

    await entitlements.require_feature(db, _effective_tenant_id(request), "sso")
    kind = body.get("kind")
    if kind not in ("oidc", "saml"):
        raise HTTPException(status_code=422, detail="kind must be 'oidc' or 'saml'")
    name = body.get("name")
    config = body.get("config") or {}
    if not name or not isinstance(config, dict):
        raise HTTPException(status_code=422, detail="name and config are required")

    try:
        stored_config = encrypt_config(config)
    except SecretsUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    tenant_id = _effective_tenant_id(request)
    row = DBSsoProvider(tenant_id=tenant_id, kind=kind, name=name, config=stored_config,
                       enabled=body.get("enabled", True))
    db.add(row)
    _audit(db, _identity(request), "sso_provider.create", None,
          {"provider_id": row.id, "kind": kind, "name": name}, status_code=201)
    await db.commit()
    return {"id": row.id, "kind": kind, "name": name, "enabled": row.enabled}


@app.get("/api/sso-providers", dependencies=[Depends(require_scope("admin"))])
async def list_sso_providers(request: Request, db: AsyncSession = Depends(get_session)):
    from .sso_crypto import mask_config

    tenant_id = _effective_tenant_id(request)
    rows = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.tenant_id == tenant_id)
    )).scalars().all()
    return {"providers": [
        {"id": r.id, "kind": r.kind, "name": r.name, "enabled": r.enabled,
         "config": mask_config(r.config)} for r in rows
    ]}


@app.get("/api/sso-providers/{provider_id}", dependencies=[Depends(require_scope("admin"))])
async def get_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    from .sso_crypto import mask_config

    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")
    return {"id": row.id, "kind": row.kind, "name": row.name, "enabled": row.enabled,
            "config": mask_config(row.config)}


@app.delete("/api/sso-providers/{provider_id}", dependencies=[Depends(require_scope("admin"))])
async def delete_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")
    await db.execute(DBSsoProvider.__table__.delete().where(DBSsoProvider.id == provider_id))
    _audit(db, _identity(request), "sso_provider.delete", None,
          {"provider_id": provider_id}, status_code=200)
    await db.commit()
    return {"status": "deleted", "id": provider_id}


@app.get("/api/sso-providers/{provider_id}/test", dependencies=[Depends(require_scope("admin"))])
async def test_sso_provider(provider_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    """`av idp test` — reachability only (fetches the IdP's own metadata document), never
    a full login round trip (that needs a real human/browser)."""
    tenant_id = _effective_tenant_id(request)
    row = (await db.execute(
        select(DBSsoProvider).where(DBSsoProvider.id == provider_id, DBSsoProvider.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SSO provider not found")

    from .sso_crypto import decrypt_config

    config = decrypt_config(row.config)
    if row.kind == "oidc":
        try:
            from .sso_oidc import _oidc_metadata

            metadata = await _oidc_metadata(config["issuer"])
            return {"ok": True, "issuer": config["issuer"],
                    "authorization_endpoint": metadata.get("authorization_endpoint"),
                    "token_endpoint": metadata.get("token_endpoint")}
        except Exception as exc:
            logger.warning("idp test for %s failed: %s", provider_id, exc)
            return {"ok": False, "error": "could not fetch the issuer metadata (see server log)"}
    else:
        return {"ok": bool(config.get("idp_metadata_url") or config.get("idp_metadata_xml")),
                "note": "SAML providers are verified via a real ACS round trip "
                        "(av idp test only confirms config is present for SAML)."}


try:
    from . import sso_oidc

    app.include_router(sso_oidc.router)
except ImportError:  # pragma: no cover -- httpx/pyjwt are core deps, this should never fire
    pass

try:
    from . import sso_saml

    app.include_router(sso_saml.router)
except ImportError:  # pragma: no cover - which branch runs depends on whether the [saml] extra is installed
    # pysaml2 (the [saml] extra) is not installed -- SAML routes simply don't exist on
    # this server: a 404 for an unmounted route, not a crash.
    logger.info("pysaml2 not installed -- SAML SSO routes are not mounted")
except Exception as exc:  # pragma: no cover - needs a broken pyOpenSSL/cryptography pairing at import time
    # pysaml2 IS installed, but importing it can transitively fail at IMPORT TIME under
    # a broken pyOpenSSL/cryptography version combination -- an installed-but-broken
    # optional dependency, not an ABSENT one, which the bare `except ImportError` above
    # was never written to catch. Degrades exactly like the ImportError case: SAML
    # routes don't mount, everything else keeps working.
    logger.warning(
        "pysaml2 is installed but failed to import cleanly (%s: %s) -- SAML SSO routes "
        "are not mounted; OIDC and every other server route are unaffected", type(exc).__name__, exc,
    )

from . import accounts  # noqa: E402

app.include_router(accounts.router)
app.include_router(handoff.routes(lambda: cache._client, lambda request: getattr(request.state, "principal", None),
                                 _handoff_source_alive))
app.include_router(trials.router)

from .billing import programs as billing_programs
from .billing import routes as billing_routes  # noqa: E402

app.include_router(billing_routes.router)
app.include_router(billing_programs.router)

from . import licenses  # noqa: E402

app.include_router(licenses.router)

from . import fabric_routes  # noqa: E402

app.include_router(fabric_routes.router)

from . import migration_routes  # noqa: E402

app.include_router(migration_routes.router)
app.include_router(holds.router)

from . import store_routes  # noqa: E402

app.include_router(store_routes.router)

from . import platform_admin, support  # noqa: E402

app.include_router(platform_admin.router)
app.include_router(support.router)

from . import price_book  # noqa: E402

app.include_router(price_book.router)

from . import trash  # noqa: E402

app.include_router(trash.router)

from . import alerts, backends, collab, compliance, org_rules, own_storage, public_pages, workload  # noqa: E402

app.include_router(collab.router)
app.include_router(alerts.router)
app.include_router(org_rules.router)
app.include_router(workload.router)
app.include_router(compliance.router)
app.include_router(own_storage.router)
app.include_router(public_pages.router)
from . import launch_check  # noqa: E402
app.include_router(launch_check.router)

try:
    from . import scim as scim_module

    app.include_router(scim_module.router)
except ImportError:  # pragma: no cover
    pass

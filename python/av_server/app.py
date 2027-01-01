"""The application: middleware, the order of the routes, and which routes write no audit row."""


import importlib
import os
import time
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.middleware.cors import CORSMiddleware
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from av_areas.registry import ROUTES as AREA_ROUTES

from .services.limits import MAX_COMMIT_BODY_BYTES
from .services.auth import _RATE_LIMITER, _REDIS_RATE_LIMITER, _enforce_project_tenant, _enforce_tenant_active, _handoff_source_alive, require_token
from . import access, accounts, alerts, collab, compliance, edition, fabric_routes, handoff, holds, launch_check, licenses, metrics, migration_routes, org_rules, own_storage, platform_admin, price_book, public_pages, rate_limit, store_routes, support, trash, trials, workload
from .billing import programs as billing_programs, routes as billing_routes
from .redis_cache import cache
from .services import idle
from .services.background import lifespan
from .services.settings import logger
from .routes import system, objects, commits, repository, events, improvers, policies, evaluation, planning, knowledge, sandbox, audit_log, webhooks, tenants, users, sso_providers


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
@app.middleware("http")
async def collect_metrics(request: Request, call_next):
    start = time.monotonic()
    idle.note_request(request.url.path, request.headers.get("origin"), start)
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


app.include_router(system.router)
app.include_router(objects.router)
app.include_router(commits.router)
app.include_router(repository.router)
app.include_router(events.router)
for _entry in AREA_ROUTES:  # the routes the areas declare
    _module, _, _name = _entry.partition(":")
    app.include_router(getattr(importlib.import_module(_module), _name))
app.include_router(improvers.router)
app.include_router(policies.router)
app.include_router(evaluation.router)
app.include_router(planning.router)
app.include_router(knowledge.router)
app.include_router(sandbox.router)
app.include_router(audit_log.router)
app.include_router(webhooks.router)
app.include_router(tenants.router)
app.include_router(users.router)
app.include_router(sso_providers.router)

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

app.include_router(accounts.router)
app.include_router(handoff.routes(lambda: cache._client, lambda request: getattr(request.state, "principal", None),
                                 _handoff_source_alive))
app.include_router(trials.router)

app.include_router(billing_routes.router)
app.include_router(billing_programs.router)

app.include_router(licenses.router)

app.include_router(fabric_routes.router)

app.include_router(migration_routes.router)
app.include_router(holds.router)

app.include_router(store_routes.router)

app.include_router(platform_admin.router)
app.include_router(support.router)

app.include_router(price_book.router)

app.include_router(trash.router)

app.include_router(collab.router)
app.include_router(alerts.router)
app.include_router(org_rules.router)
app.include_router(workload.router)
app.include_router(compliance.router)
app.include_router(own_storage.router)
app.include_router(public_pages.router)
app.include_router(launch_check.router)

try:
    from . import scim as scim_module

    app.include_router(scim_module.router)
except ImportError:  # pragma: no cover
    pass

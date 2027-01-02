"""The application: middleware, the order of the routes, and which routes write no audit row."""


import importlib
import inspect
import os
import time
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.middleware.cors import CORSMiddleware
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from av_areas.registry import ROUTES as AREA_ROUTES

from .services.limits import MAX_COMMIT_BODY_BYTES
from .services.auth import _RATE_LIMITER, _REDIS_RATE_LIMITER, _enforce_project_tenant, _enforce_tenant_active, _handoff_source_alive, require_token
from . import access, alerts, collab, edition, fabric_routes, handoff, metrics, org_rules, own_storage, public_pages, rate_limit, store_routes, workload
from .redis_cache import cache
from .services import idle
from .services.background import lifespan
from .services.settings import logger
from .routes import system, events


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

_ROUTE_SETTINGS = inspect.signature(app.router.add_api_route).parameters


def mount(part: APIRouter) -> None:
    """Puts the routes of a part on the application itself, as `@app.get` would. `include_router` keeps every part as a
    layer of its own, and each request walks all of them."""
    for route in part.routes:
        inner = getattr(route, "original_router", None)  # a part that includes parts
        if inner is not None:
            mount(inner)
            continue
        settings = {name: getattr(route, name) for name in _ROUTE_SETTINGS if hasattr(route, name)}
        app.router.add_api_route(**settings, route_class_override=type(route))


mount(system.router)
mount(events.router)
for _entry in AREA_ROUTES:  # the routes the areas declare
    _module, _, _name = _entry.partition(":")
    mount(getattr(importlib.import_module(_module), _name))

try:
    from . import sso_oidc

    mount(sso_oidc.router)
except ImportError:  # pragma: no cover -- httpx/pyjwt are core deps, this should never fire
    pass

try:
    from . import sso_saml

    mount(sso_saml.router)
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

mount(handoff.routes(lambda: cache._client, lambda request: getattr(request.state, "principal", None), _handoff_source_alive))

mount(fabric_routes.router)

mount(store_routes.router)

mount(collab.router)
mount(alerts.router)
mount(org_rules.router)
mount(workload.router)
mount(own_storage.router)
mount(public_pages.router)

"""Every route is public, account, tenant or platform. A new route fails here until someone decides which."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import server_module  # noqa: E402,F401
from _routes import all_routes  # noqa: E402
from av_areas.registry import TENANT_PREFIXES as AREA_PREFIXES  # noqa: E402

PUBLIC = {"/api/health", "/api/ready", "/api/pricing", "/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc",
          "/api/store/index", "/api/workload/token", "/api/billing/webhook/{provider}",
          "/api/public/{slug}", "/api/public/{slug}/badge.svg", "/api/public/{slug}/report"}
#: Login flows, the caller's own identity and the account's own billing, licenses and support.
ACCOUNT_PREFIXES = ("/api/auth/", "/api/account/", "/api/billing/", "/api/licenses", "/api/support/")
#: Scoped to the caller's workspace by tenancy, project rules and row-level security.
TENANT_PREFIXES = (
    "/api/action-logs", "/api/admin/audit", "/api/admin/webhook-deliveries", "/api/blackboard", "/api/budgets",
    "/api/canary-results", "/api/causal-links", "/api/change-sets", "/api/commits", "/api/critiques", "/api/dashboard",
    "/api/eval/", "/api/events", "/api/freeze", "/api/improver", "/api/lessons", "/api/objects", "/api/plans",
    "/api/policy-packs", "/api/projects", "/api/refs", "/api/reviews", "/api/role", "/api/runs", "/api/sandbox",
    "/api/scheduler", "/api/search", "/api/sso-providers", "/api/stats", "/api/strategy", "/api/sync", "/api/tasks",
    "/api/tenants/me", "/api/tokens", "/api/tool-manifests", "/api/users", "/api/webhooks", "/scim/v2/",
    "/api/activity", "/api/alerts", "/api/comments", "/api/compliance", "/api/driver", "/api/fabric", "/api/holds",
    "/api/mentions", "/api/migration", "/api/org-rules", "/api/public-pages", "/api/storage", "/api/store/events",
    "/api/trash", "/api/workload/",
)
#: The operator's own pages: every one of them needs a platform role.
PLATFORM_PREFIX = "/api/platform/"
#: Server-wide: these need a platform role, or a default-tenant admin on a self-hosted server.
PLATFORM = {
    ("GET", "/api/metrics"), ("POST", "/api/admin/gc"), ("DELETE", "/api/admin/audit"), ("GET", "/api/admin/audit/verify"),
    ("POST", "/api/tenants"), ("GET", "/api/tenants"), ("GET", "/api/tenants/{tenant_ref}"),
    ("PATCH", "/api/tenants/{tenant_ref}"), ("GET", "/api/tenants/{tenant_ref}/entitlements"),
    ("PUT", "/api/tenants/{tenant_ref}/entitlements"), ("POST", "/api/tenants/{tenant_ref}/suspend"),
    ("POST", "/api/tenants/{tenant_ref}/resume"), ("POST", "/api/licenses/revoke"),
}


def _routes():
    for route in all_routes(server_module.app.routes):
        for method in sorted(getattr(route, "methods", None) or ()):
            if method not in ("HEAD", "OPTIONS"):
                yield method, route


def _needs_platform(route):
    dependant = getattr(route, "dependant", None)
    return dependant is not None and any("require_platform" in getattr(d.call, "__qualname__", "") for d in dependant.dependencies)


def test_every_route_is_classified_exactly_once():
    platform, unclassified = set(), []
    for method, route in _routes():
        path = route.path
        if _needs_platform(route):
            platform.add((method, path))
        elif path not in PUBLIC and not path.startswith(ACCOUNT_PREFIXES + TENANT_PREFIXES + AREA_PREFIXES):
            unclassified.append((method, path))
    assert not unclassified, f"classify these routes: {unclassified}"
    operator = {(method, path) for method, path in platform if path.startswith(PLATFORM_PREFIX)}
    assert platform - operator == PLATFORM
    assert operator == {(method, route.path) for method, route in _routes() if route.path.startswith(PLATFORM_PREFIX)}


def test_every_route_sits_on_the_application_and_is_checked_by_it():
    from fastapi.routing import APIRoute

    # a router kept as a layer of its own is walked by every request
    assert not [route for route in server_module.app.routes if hasattr(route, "original_router")]
    checks = [dependency.dependency for dependency in server_module.app.router.dependencies]
    assert len(checks) == 4
    open_ones = [route.path for route in server_module.app.routes if isinstance(route, APIRoute)
                 and [dependency.dependency for dependency in route.dependencies][:4] != checks]
    assert not open_ones

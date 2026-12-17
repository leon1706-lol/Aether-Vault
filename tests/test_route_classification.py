"""Every route is public, account, tenant or platform. A new route fails here until someone decides which."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import server_module  # noqa: E402,F401

PUBLIC = {"/api/health", "/api/ready", "/api/pricing", "/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc"}
#: Login flows and the caller's own identity.
ACCOUNT_PREFIXES = ("/api/auth/",)
#: Scoped to the caller's workspace by tenancy, project rules and row-level security.
TENANT_PREFIXES = (
    "/api/action-logs", "/api/admin/audit", "/api/admin/webhook-deliveries", "/api/blackboard", "/api/budgets",
    "/api/canary-results", "/api/causal-links", "/api/change-sets", "/api/commits", "/api/critiques", "/api/dashboard",
    "/api/eval/", "/api/events", "/api/freeze", "/api/improver", "/api/lessons", "/api/objects", "/api/plans",
    "/api/policy-packs", "/api/projects", "/api/refs", "/api/reviews", "/api/role", "/api/runs", "/api/sandbox",
    "/api/scheduler", "/api/search", "/api/sso-providers", "/api/stats", "/api/strategy", "/api/sync", "/api/tasks",
    "/api/tenants/me", "/api/tokens", "/api/tool-manifests", "/api/users", "/api/webhooks", "/scim/v2/",
)
#: Server-wide: these need a platform role, or a default-tenant admin on a self-hosted server.
PLATFORM = {
    ("GET", "/api/metrics"), ("POST", "/api/admin/gc"), ("DELETE", "/api/admin/audit"), ("GET", "/api/admin/audit/verify"),
    ("POST", "/api/tenants"), ("GET", "/api/tenants"), ("GET", "/api/tenants/{tenant_ref}"),
    ("PATCH", "/api/tenants/{tenant_ref}"), ("GET", "/api/tenants/{tenant_ref}/entitlements"),
    ("PUT", "/api/tenants/{tenant_ref}/entitlements"), ("POST", "/api/tenants/{tenant_ref}/suspend"),
    ("POST", "/api/tenants/{tenant_ref}/resume"),
}


def _routes():
    for route in server_module.app.routes:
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
        elif path not in PUBLIC and not path.startswith(ACCOUNT_PREFIXES + TENANT_PREFIXES):
            unclassified.append((method, path))
    assert not unclassified, f"classify these routes: {unclassified}"
    assert platform == PLATFORM

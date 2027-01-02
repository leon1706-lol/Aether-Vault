"""Static proof that every mutating server route is either audited or explicitly exempt.

v1.2.5 (WP-2): before this file, four mutating routes wrote no audit_log row at all
(object upload, GC, the batch-objects existence check, and webhook test-delivery) — a
silent, undetectable gap since nothing failed, the trail was just incomplete. This walks
FastAPI's real route table (no Postgres needed — pure source inspection) and asserts every
POST/PUT/PATCH/DELETE endpoint, of the app and of every router in it, either calls `audit(`/`_audit(` in its own source
(or in a helper of its module) or is listed in `AUDIT_EXEMPT_ROUTES` with a documented reason. New mutating routes fail this test by
default until someone makes that call deliberately — coverage can't silently regress again.
"""

import inspect
import re

import pytest

pytest.importorskip("fastapi", reason="server extras not installed")

from fastapi import APIRouter, FastAPI  # noqa: E402

from python.av_server import server as server_module  # noqa: E402

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_CALL_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")


_AUDIT_RE = re.compile(r"(\b|_)audit\(")  # `audit(`, `_audit(` and helpers named like `_hold_audit(`


def _module_functions(module) -> dict[str, object]:
    return {
        name: obj for name, obj in vars(module).items()
        if inspect.isfunction(obj) and getattr(obj, "__module__", None) == module.__name__
    }


def _transitive_source(func, funcs_by_name: dict[str, object], depth: int = 2,
                        seen: set | None = None) -> str:
    """The endpoint's own source, plus (one level deep by default) the source of any
    other module-level function it calls by name — thin `return await _helper(...)`
    route wrappers (e.g. complete_run/fail_run -> _finish_run) are the established
    pattern in this file, and a pure single-function text scan would false-positive on
    every one of them."""
    seen = seen if seen is not None else set()
    name = getattr(func, "__name__", None)
    if name in seen:
        return ""
    seen.add(name)
    try:
        source = inspect.getsource(func)
    except (OSError, TypeError):
        return ""
    if depth <= 0:
        return source
    called_names = set(_CALL_RE.findall(source))
    extra = []
    for called in called_names & funcs_by_name.keys():
        extra.append(_transitive_source(funcs_by_name[called], funcs_by_name, depth - 1, seen))
    return source + "\n".join(extra)


def _iter_routes_recursive(routes):
    """Newer FastAPI/Starlette (found live: fastapi 0.141.1 + starlette>=1.6, NOT pinned
    by this repo's own `fastapi>=0.104.0` floor, so a fresh `pip install` can pick either
    up at any time) represents a router mounted via `app.include_router(...)` as an
    opaque, private `_IncludedRouter` wrapper in `app.routes` instead of flattening its
    routes eagerly — it has no `.path`/`.methods`/`.endpoint` of its own, only an
    `original_router` (the real `APIRouter` passed to `include_router()`) resolved
    lazily. `sso_oidc.router`/`sso_saml.router`/`scim.router` (v1.3.3) are the FIRST use
    of `include_router()` anywhere in this codebase — every other route here is a bare
    `@app.get/post/...` decorator, which is why this never surfaced before. Matched
    structurally (`hasattr(route, "original_router")`), not via `isinstance` against the
    private class name, so this keeps working if that name changes again in a future
    FastAPI release."""
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            yield from _iter_routes_recursive(original_router.routes)
        else:
            yield route


def _mutating_routes(routes=None):
    seen: set[tuple[str, str]] = set()
    for route in _iter_routes_recursive(server_module.app.routes if routes is None else routes):
        methods = getattr(route, "methods", None)
        endpoint = getattr(route, "endpoint", None)
        path = getattr(route, "path", None)
        if not methods or endpoint is None or path is None:
            continue
        for method in methods & _MUTATING_METHODS:
            seen.add((method, path, endpoint))
    return seen


def _unaudited(routes, exempt) -> list[tuple[str, str, str]]:
    missing = []
    for method, path, endpoint in routes:
        if (method, path) in exempt:
            continue
        source = _transitive_source(endpoint, _module_functions(inspect.getmodule(endpoint)))
        if not source:
            missing.append((method, path, "source unavailable"))
        elif not _AUDIT_RE.search(source):
            missing.append((method, path, "no audit call (direct or one helper deep) and not in AUDIT_EXEMPT_ROUTES"))
    return missing


def test_every_mutating_route_is_audited_or_explicitly_exempt():
    missing = _unaudited(_mutating_routes(), server_module.AUDIT_EXEMPT_ROUTES)
    assert not missing, (
        "Mutating route(s) with no audit trail and no documented exemption:\n"
        + "\n".join(f"  {m} {p} — {why}" for m, p, why in missing)
    )


async def _planted_helper():
    await audit(None)  # noqa: F821 - only its source is read


def test_a_route_of_any_router_is_checked_and_a_planted_one_is_found():
    inner, outer = APIRouter(), APIRouter()

    @inner.post("/api/planted")
    async def planted():
        return {}

    @inner.post("/api/through-a-helper")
    async def through_a_helper():
        return await _planted_helper()

    outer.include_router(inner)
    app = FastAPI()
    app.include_router(outer)
    assert [(m, p) for m, p, _ in _unaudited(_mutating_routes(app.routes), set())] == [("POST", "/api/planted")]


def test_exempt_routes_still_exist_and_are_actually_mutating():
    """Guards the exemption list itself from going stale (a route renamed/removed should
    fail loudly here, not silently stop being checked at all)."""
    live = {(method, path) for method, path, _ in _mutating_routes()}
    for entry in server_module.AUDIT_EXEMPT_ROUTES:
        assert entry in live, f"AUDIT_EXEMPT_ROUTES has a stale entry: {entry}"

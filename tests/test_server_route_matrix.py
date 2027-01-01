# ruff: noqa: F811
"""Every server route called with empty and malformed input: none may answer 5xx.

Path parameters are filled with placeholders, so these calls mostly exercise validation and
not-found branches; the invariant is that bad input is always a 4xx and never an unhandled error.
"""
import re
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401
from _routes import all_routes  # noqa: E402

ADMIN = {"Authorization": "Bearer trainer-token-12345"}
SKIP = re.compile(r"restore|/api/events|/ws|backup/create|/shutdown|stream|/docs|/redoc|openapi|/metrics")
PLACEHOLDERS = {"hash": "a" * 64, "commit_hash": "b" * 64}
BODIES = [None, {}, {"project_id": "p", "id": "x", "name": "n"}, [], "text"]


def routes():
    out = []
    for route in all_routes(server_module.app.routes):
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        if not methods or not path or SKIP.search(path):
            continue
        for method in sorted(methods - {"HEAD", "OPTIONS"}):
            out.append((method, path))
    return out


def fill(path):
    return re.sub(r"\{([^}:]+)(?::[^}]*)?\}", lambda m: PLACEHOLDERS.get(m.group(1), "x"), path)


def test_the_matrix_finds_the_routes():
    found = routes()
    assert len(found) > 100 and ("GET", "/api/health") in found


def test_no_route_answers_5xx_to_bad_input(db, scoped_users):
    bad = []
    for method, path in routes():
        url = fill(path)
        for body in BODIES:
            kwargs = {"headers": ADMIN}
            if method in ("POST", "PUT", "PATCH", "DELETE") and body is not None:
                if isinstance(body, str):
                    kwargs.update(content=body, headers={**ADMIN, "Content-Type": "application/json"})
                else:
                    kwargs["json"] = body
            resp = db.request(method, url, **kwargs)
            if resp.status_code >= 500:
                bad.append((method, path, repr(body)[:30], resp.status_code))
            if method == "GET":
                break
    assert not bad, "\n".join(map(str, bad[:40]))

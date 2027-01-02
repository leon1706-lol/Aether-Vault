# ruff: noqa: F811
"""The access rules against a real server: readers, grants, the last admin, platform routes, project roles."""
import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import (  # noqa: E402,F401
    AV_TEST_DATABASE_URL, client, db, scoped_users, server_module, tenancy_enforced, two_tenants,
)
from _routes import all_routes  # noqa: E402

ROOT = {"Authorization": "Bearer trainer-token-12345"}
READER = {"Authorization": "Bearer reader-token-12345"}


def commit_body(project, letter="c"):
    return {"hash": letter * 64, "message": "m", "root_tree_hash": "1" * 64, "project_id": project, "project_name": project}


def sql(statement, *args):
    async def _run():
        import asyncpg

        conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.fetch(statement, *args)
        finally:
            await conn.close()

    return asyncio.run(_run())


def role_id(client, name, headers=ROOT):
    return next(r["id"] for r in client.get("/api/roles", headers=headers).json()["roles"] if r["name"] == name)


def make_user(client, name, headers=ROOT):
    return client.post("/api/users", json={"username": name}, headers=headers).json()["id"]


def bind(client, subject_type, subject_id, role, headers=ROOT, **extra):
    return client.post("/api/role-bindings", headers=headers,
                       json={"subject_type": subject_type, "subject_id": subject_id, "role_id": role_id(client, role), **extra})


def mint(client, name, headers=ROOT, **extra):
    return client.post("/api/tokens", json={"name": name, **extra}, headers=headers)


def forget_cached_principals():
    import python.av_server.identity as identity_module

    identity_module._principal_cache.clear()


def test_required_auth_refuses_missing_and_unknown_tokens(db, monkeypatch):
    token = mint(db, "ci").json()["token"]
    monkeypatch.setenv("AV_REQUIRE_AUTH", "1")
    assert db.get("/api/projects").status_code == 401
    assert db.get("/api/projects", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert db.get("/api/projects", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert db.get("/api/health").status_code == 200 and db.get("/api/pricing").status_code == 200


def test_a_cloud_server_serves_no_docs_and_refuses_to_start_half_configured():
    code = ("import os, av_server.server as s, av_server.edition as e\n"
            "assert s.app.docs_url is None and s.app.openapi_url is None and '/docs' not in s._AUTH_EXEMPT_PATHS\n"
            "assert s.storage.legacy_fallback is False and e.missing_cloud_settings()\n")
    env = {**os.environ, "AV_EDITION": "cloud", "AV_DATA_DIR": tempfile.mkdtemp()}
    run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr


def test_a_reader_reads_but_cannot_write(db, scoped_users):
    digest = "a" * 64
    assert db.post(f"/api/objects/{digest}", content=b"x", headers=READER).status_code == 403
    pushed = db.post("/api/commits", json=commit_body("p"), headers=READER)
    assert pushed.status_code == 403 and pushed.json()["detail"] == {"error": "scope_denied", "required_scope": "write"}
    assert db.put("/api/refs/p/main", json={"commit_hash": "c" * 64}, headers=READER).status_code == 403
    assert db.get("/api/projects", headers=READER).status_code == 200
    assert db.post("/api/sync/batch-objects", json={"hashes": []}, headers=READER).status_code != 403


def test_pricing_is_public_and_open_to_every_origin(db):
    response = db.get("/api/pricing", headers={"Origin": "https://somewhere.example"})
    assert response.status_code == 200 and response.headers["access-control-allow-origin"] == "*"
    plans = response.json()["plans"]
    assert plans["pro"]["base"] == 800 and "pin" in plans["pro"]["all_features"]


def test_server_wide_routes_refuse_another_workspaces_admin(two_tenants, db):
    other = two_tenants["headers_b"]
    sql("INSERT INTO role_bindings (id, tenant_id, subject_type, subject_id, role_id, scope_type, created_by, created_at) "
        "SELECT $1, tenant_id, 'token', id, 'role-admin', 'tenant', 'test', now() FROM api_tokens WHERE tenant_id = $2",
        uuid.uuid4().hex, two_tenants["tenant_b_id"])
    forget_cached_principals()
    assert db.get("/api/tenants/me", headers=other).status_code == 200
    for method, url in (("get", "/api/tenants"), ("get", f"/api/tenants/{two_tenants['tenant_a_id']}"),
                        ("post", f"/api/tenants/{two_tenants['tenant_a_id']}/suspend"), ("post", "/api/admin/gc"),
                        ("get", "/api/metrics")):
        refused = db.request(method.upper(), url, headers=other)
        assert refused.status_code == 403 and "platform" in refused.text, (url, refused.text)
    assert db.get("/api/tenants", headers=ROOT).status_code == 200


def test_nobody_can_hand_out_more_than_they_hold(db, scoped_users):
    created = db.post("/api/roles", json={"name": "usermanager", "permissions": ["user:write", "token:write"]}, headers=ROOT)
    assert created.status_code == 200
    manager = make_user(db, "manager")
    assert bind(db, "user", manager, "usermanager").status_code == 200
    raw = mint(db, "manager-token").json()
    sql("UPDATE api_tokens SET user_id = $1 WHERE id = $2", manager, raw["id"])
    forget_cached_principals()
    headers = {"Authorization": f"Bearer {raw['token']}"}
    escalate = bind(db, "user", manager, "owner", headers=headers)
    assert escalate.status_code == 403 and escalate.json()["detail"]["reason"] == "grant_exceeds_creator"
    assert mint(db, "sneaky", headers=headers, scopes=["admin"]).status_code == 403
    assert mint(db, "fine", headers=headers, scopes=["read", "user:write"]).status_code == 200


def test_the_last_admin_keeps_the_role(db, scoped_users):
    boss = make_user(db, "boss")
    binding = bind(db, "user", boss, "admin").json()["id"]
    revoke = db.post(f"/api/role-bindings/{binding}/revoke", headers=ROOT)
    assert revoke.status_code == 422 and "last admin" in revoke.text
    assert db.post(f"/api/users/{boss}/suspend", headers=ROOT).status_code == 422
    assert db.delete(f"/api/users/{boss}", headers=ROOT).status_code == 422
    deputy = make_user(db, "deputy")
    assert bind(db, "user", deputy, "admin").status_code == 200
    assert db.post(f"/api/role-bindings/{binding}/revoke", headers=ROOT).status_code == 200


def test_private_webhook_targets_are_refused_when_asked(db, monkeypatch):
    monkeypatch.setenv("AV_BLOCK_PRIVATE_URLS", "1")
    for url in ("http://127.0.0.1:6379/", "http://169.254.169.254/latest/meta-data", "http://[::1]/"):
        refused = db.post("/api/webhooks", json={"url": url, "secret": "s", "kinds": ["commit"]})
        assert refused.status_code == 422 and "private" in refused.text, (url, refused.text)
    monkeypatch.delenv("AV_BLOCK_PRIVATE_URLS")
    assert db.post("/api/webhooks", json={"url": "http://127.0.0.1:1/", "secret": "s", "kinds": ["commit"]}).status_code == 200


def test_a_project_role_stays_in_its_project(db, scoped_users):
    for project, letter in (("alpha", "a"), ("beta", "b")):
        assert db.post("/api/commits", json=commit_body(project, letter), headers=ROOT).status_code in (200, 201)
    token = mint(db, "alpha-only").json()
    assert bind(db, "token", token["id"], "maintainer", scope_type="project", scope_id="alpha").status_code == 200
    forget_cached_principals()
    headers = {"Authorization": f"Bearer {token['token']}"}
    assert [p["project_id"] for p in db.get("/api/projects", headers=headers).json()["projects"]] == ["alpha"]
    assert db.get("/api/runs?project_id=alpha", headers=headers).status_code == 200
    assert db.get("/api/runs?project_id=beta", headers=headers).status_code == 404
    assert db.get("/api/runs", headers=headers).status_code == 403
    assert db.get(f"/api/commits/{'a' * 64}", headers=headers).status_code == 200
    assert db.get(f"/api/commits/{'b' * 64}", headers=headers).status_code == 404
    assert db.post("/api/commits", json=commit_body("beta", "d"), headers=headers).status_code == 403
    assert db.put("/api/refs/beta/main", json={"commit_hash": "b" * 64}, headers=headers).status_code == 403
    assert db.put("/api/refs/alpha/main", json={"commit_hash": "a" * 64}, headers=headers).status_code == 200
    # naming your own project in one place never opens another one named elsewhere in the same request
    assert db.post("/api/commits?project_id=alpha", json=commit_body("beta", "f"), headers=headers).status_code == 422
    assert db.put("/api/refs/beta/main?project_id=alpha", json={"commit_hash": "b" * 64}, headers=headers).status_code == 422
    assert db.get("/api/refs/beta/main?project_id=alpha", headers=headers).status_code == 422
    assert db.post("/api/fabric/grant?project_id=alpha", json={"project_id": "beta", "commit": "b" * 64},
                   headers=headers).status_code == 422
    assert db.get(f"/api/commits/{'f' * 64}", headers=ROOT).status_code == 404  # nothing was stored
    # an id says which project it belongs to, whatever else the request claims
    assert db.get(f"/api/commits/{'b' * 64}?project_id=alpha", headers=headers).status_code == 404
    run = db.post("/api/runs", json={"project_id": "beta", "run_id": "beta-run", "name": "r"}, headers=ROOT)
    assert run.status_code in (200, 201), run.text
    beta_run = run.json().get("id") or run.json()["run_id"]
    assert db.get(f"/api/runs/{beta_run}?project_id=alpha", headers=headers).status_code == 404
    assert db.get(f"/api/runs/{beta_run}", headers=ROOT).status_code == 200
    assert db.get("/api/runs/no-such-run?project_id=alpha", headers=headers).status_code == 404
    # both sides of a comparison are checked, not only the first
    assert db.get(f"/api/commits/{'a' * 64}/diff/{'b' * 64}", headers=headers).status_code == 404
    assert db.get(f"/api/commits/{'b' * 64}/diff/{'a' * 64}", headers=headers).status_code == 404
    assert db.get(f"/api/commits/{'a' * 64}/diff/{'a' * 64}", headers=headers).status_code == 200


def test_no_read_route_shows_another_workspaces_data(two_tenants, tenancy_enforced, db):
    mine, theirs = two_tenants["headers_a"], two_tenants["headers_b"]
    marker, project, digest = "zz-private-marker", "tenant-a-project", "e" * 64
    body = {**commit_body(project, "e"), "message": marker, "project_name": marker, "tags": [marker]}
    assert db.post("/api/commits", json=body, headers=mine).status_code in (200, 201)
    assert db.put(f"/api/refs/{project}/main", json={"commit_hash": digest}, headers=mine).status_code == 200
    ids = {"hash": digest, "base_hash": digest, "target_hash": digest, "project_id": project,
           "ref_name": f"{project}/main", "tenant_ref": two_tenants["tenant_a_id"]}
    for url, payload, key in (
            ("/api/runs", {"project_id": project, "name": marker}, "run_id"),
            ("/api/webhooks", {"url": f"http://{marker}.invalid/", "secret": "s", "kinds": ["commit"], "project_id": project}, "webhook_id"),
            ("/api/tasks", {"project_id": project, "title": marker, "description": marker}, "task_id"),
            ("/api/strategy", {"project_id": project, "text": marker, "title": marker}, "entry_id"),
            ("/api/blackboard", {"project_id": project, "text": marker, "topic": marker}, "entry_id")):
        created = db.post(url, json=payload, headers=mine)
        if created.status_code < 300:
            ids[key] = created.json().get("id") or created.json().get("run_id") or ids.get(key)
    assert "run_id" in ids

    leaks = []
    for route in all_routes(server_module.app.routes):
        if "GET" not in (getattr(route, "methods", None) or ()) or route.path.startswith(("/docs", "/openapi", "/redoc")):
            continue
        path = route.path
        for name, value in ids.items():
            path = path.replace("{%s}" % name, value).replace("{%s:path}" % name, value)
        if "{" in path or path == "/api/events":
            continue
        for query in ("", f"?project_id={project}"):
            response = db.get(path + query, headers=theirs)
            assert response.status_code < 500, (path + query, response.text)
            if marker in response.text:
                leaks.append((path + query, response.status_code))
    events = db.get("/api/events?since=0&wait=0", headers=theirs)
    if marker in events.text:
        leaks.append(("/api/events", events.status_code))
    assert not leaks, leaks
    assert db.put(f"/api/refs/{project}/main", json={"commit_hash": "f" * 64}, headers=theirs).status_code == 403
    assert db.post("/api/runs", json={"project_id": project, "name": "x"}, headers=theirs).status_code == 403


def test_a_project_role_never_reaches_the_workspace(db, scoped_users):
    """An admin of one project, naming that project on a route about the whole workspace, gets nothing from the role."""
    assert db.post("/api/commits", json=commit_body("alpha", "a"), headers=ROOT).status_code in (200, 201)
    token = mint(db, "alpha-admin").json()
    assert bind(db, "token", token["id"], "admin", scope_type="project", scope_id="alpha").status_code == 200
    forget_cached_principals()
    headers = {"Authorization": f"Bearer {token['token']}"}
    for method, path, body in [("GET", "/api/users", None), ("POST", "/api/users", {"username": "x", "project_id": "alpha"}),
                               ("GET", "/api/tokens", None), ("POST", "/api/tokens", {"name": "more", "project_id": "alpha"}),
                               ("GET", "/api/role-bindings", None), ("GET", "/api/webhooks", None),
                               ("GET", "/api/workload/issuers", None), ("DELETE", "/api/fabric/members/x", None),
                               ("GET", "/api/admin/webhook-deliveries", None)]:
        for suffix in ("", "?project_id=alpha"):
            answer = db.request(method, path + suffix, json=body, headers=headers)
            assert answer.status_code == 403, (method, path + suffix, answer.text)
    # a webhook of the whole workspace is not one of alpha's
    everywhere = db.post("/api/webhooks", json={"url": "https://example.com/hook", "secret": "s"}, headers=ROOT)
    assert everywhere.status_code in (200, 201), everywhere.text
    hook = everywhere.json().get("id") or everywhere.json()["webhook"]["id"]
    assert db.delete(f"/api/webhooks/{hook}?project_id=alpha", headers=headers).status_code == 403
    # what the role is for still works
    assert db.get("/api/admin/audit?project_id=alpha", headers=headers).status_code == 200
    assert db.post("/api/webhooks", json={"url": "https://example.com/a", "secret": "s", "project_id": "alpha"},
                   headers=headers).status_code in (200, 201)


def test_a_project_role_cannot_point_at_another_projects_records(db, scoped_users):
    """Creating something in your own project that refers to another project's record changes that record's standing."""
    import hashlib

    for project, letter in (("alpha", "a"), ("beta", "b")):
        assert db.post("/api/commits", json=commit_body(project, letter), headers=ROOT).status_code in (200, 201)
    content = b"a change"
    digest = hashlib.sha256(content).hexdigest()
    assert db.post(f"/api/objects/{digest}", content=content, headers=ROOT).status_code in (200, 201)
    sets = {}
    for project in ("alpha", "beta"):
        made = db.post("/api/change-sets", json={"project_id": project, "object_id": digest, "kind": "config"}, headers=ROOT)
        assert made.status_code in (200, 201), made.text
        sets[project] = made.json()["id"]
    token = mint(db, "alpha-reviewer").json()
    assert bind(db, "token", token["id"], "admin", scope_type="project", scope_id="alpha").status_code == 200
    forget_cached_principals()
    headers = {"Authorization": f"Bearer {token['token']}"}

    def review(project, **extra):
        return db.post("/api/reviews", headers=headers,
                       json={"target_type": "change_set", "target_id": sets[project], "decision": "approve", **extra})

    assert review("beta", project_id="alpha").status_code == 403  # the target decides, not the claim
    assert review("beta").status_code == 403
    assert review("alpha").status_code in (200, 201)

    def link(commit):
        return db.post("/api/causal-links", headers=headers,
                       json={"project_id": "alpha", "cause_type": "commit", "cause_ref": commit, "effect_metric": "loss"})

    assert link("b" * 64).status_code == 403
    assert link("a" * 64).status_code in (200, 201)
    # and a record attached to one of your own has to be yours as well
    digest_of = hashlib.sha256(content).hexdigest()
    plan = db.post("/api/plans", json={"project_id": "beta", "object_id": digest_of}, headers=ROOT)
    assert plan.status_code in (200, 201), plan.text
    own = db.post("/api/runs", json={"project_id": "alpha", "name": "mine"}, headers=ROOT).json()
    own_run = own.get("id") or own["run_id"]
    attach = db.post(f"/api/runs/{own_run}/plan", json={"plan_id": plan.json()["id"]}, headers=headers)
    assert attach.status_code == 403, attach.text

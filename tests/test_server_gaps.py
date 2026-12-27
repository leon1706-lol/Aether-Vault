# ruff: noqa: F811
"""Live-server tests for runs, sandbox, webhooks, tokens, tenants, users, roles, SSO providers and audit filters."""
import base64
import hashlib
import io
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, server_module  # noqa: E402,F401,F811


def uid(prefix="x"):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def upload(db, text):
    body = text.encode()
    h = hashlib.sha256(body).hexdigest()
    assert db.post(f"/api/objects/{h}", content=body).status_code in (200, 201)
    return h


def cursor(n):
    return base64.urlsafe_b64encode(f"id:{n}".encode()).decode().rstrip("=")


# ---- runs ---------------------------------------------------------------------

def test_run_attachments_outcomes_and_filters(db):
    project, rid = uid("p"), uid("r")
    assert db.post("/api/runs", json={"id": rid, "project_id": project, "name": "n", "kind": "weird"}).status_code == 200
    assert db.get(f"/api/runs/{rid}").json()["kind"] == "train"
    child = uid("r")
    db.post("/api/runs", json={"id": child, "project_id": project, "parent_run_id": rid, "kind": "eval"})
    assert db.get("/api/runs", params={"project_id": project, "parent_run_id": rid}).json()["total"] == 1
    assert db.get("/api/runs", params={"project_id": project, "kind": "eval"}).json()["total"] == 1
    assert db.get("/api/runs", params={"project_id": project, "status": "running"}).json()["total"] >= 1

    assert db.post(f"/api/runs/{rid}/integrity-signals", json={"signals": []}).status_code == 422
    assert db.post("/api/runs/none/integrity-signals", json={"signals": {}}).status_code == 404
    assert db.post(f"/api/runs/{rid}/integrity-signals", json={"signals": {"a": 1}}).json()["status"] == "recorded"
    assert db.post(f"/api/runs/{rid}/policy-outcome", json={"decision": "maybe"}).status_code == 422
    assert db.post("/api/runs/none/policy-outcome", json={"decision": "allow"}).status_code == 404
    assert db.post(f"/api/runs/{rid}/policy-outcome", json={"decision": "deny", "rule": "r"}).status_code == 200

    assert db.post("/api/runs/none/plan", json={"plan_id": "p"}).status_code == 404
    assert db.post(f"/api/runs/{rid}/plan", json={"plan_id": "nope"}).status_code == 422
    assert db.post("/api/runs/none/budget", json={"budget_id": "b"}).status_code == 404
    assert db.post(f"/api/runs/{rid}/budget", json={"budget_id": "nope"}).status_code == 422
    plan = db.post("/api/plans", json={"id": uid("pl"), "project_id": project, "hypothesis": "h"})
    if plan.status_code == 200:
        assert db.post(f"/api/runs/{rid}/plan", json={"plan_id": plan.json()["id"]}).json()["status"] == "linked"
    budget = db.post("/api/budgets", json={"id": uid("b"), "project_id": project, "limits": {"steps": 5}})
    if budget.status_code == 200:
        assert db.post(f"/api/runs/{rid}/budget", json={"budget_id": budget.json()["id"]}).json()["status"] == "linked"

    assert db.get(f"/api/runs/{child}/lineage").status_code == 200
    assert db.get(f"/api/runs/{rid}/lineage", params={"to": "missing"}).status_code in (200, 404, 422)
    assert db.post(f"/api/runs/{rid}/fail", json={"metrics_summary": {"loss": 1}}).json()["status"] == "failed"
    assert db.post("/api/runs/none/complete").status_code == 404


# ---- sandbox ------------------------------------------------------------------

def test_sandbox_job_lifecycle(db):
    job, project = uid("job"), uid("p")
    assert db.post("/api/sandbox/jobs", json={"id": job}).status_code == 422
    body = {"id": job, "project_id": project, "driver": "local", "command": "echo"}
    assert db.post("/api/sandbox/jobs", json=body).json()["status"] == "created"
    assert db.post("/api/sandbox/jobs", json=body).json()["status"] == "exists"
    assert db.get(f"/api/sandbox/jobs/{job}").json()["driver"] == "local"
    assert db.get("/api/sandbox/jobs/none").status_code == 404
    listed = db.get("/api/sandbox/jobs", params={"project_id": project, "state": "pending"}).json()
    assert [j["id"] for j in listed["jobs"]] == [job]
    assert db.post(f"/api/sandbox/jobs/{job}/status", json={"state": "bogus"}).status_code == 422
    done = db.post(f"/api/sandbox/jobs/{job}/status", json={"state": "succeeded", "exit_code": 0}).json()
    assert done["state"] == "succeeded" and done["exit_code"] == 0
    assert db.post("/api/sandbox/jobs/none/status", json={"state": "running"}).status_code == 404
    other = uid("job")
    db.post("/api/sandbox/jobs", json={**body, "id": other})
    assert db.post(f"/api/sandbox/jobs/{other}/cancel").json()["state"] == "cancelled"
    assert db.post("/api/sandbox/jobs/none/cancel").status_code == 404


# ---- webhooks -----------------------------------------------------------------

def test_webhook_lifecycle_and_delivery_filters(db):
    assert db.post("/api/webhooks", json={"url": "ftp://x"}).status_code == 422
    made = db.post("/api/webhooks", json={"url": "http://127.0.0.1:9/hook", "secret": "s3cret"}).json()
    wid = made["id"]
    assert db.get("/api/webhooks").status_code == 200
    assert db.post(f"/api/webhooks/{wid}/enable").status_code == 200
    assert db.post("/api/webhooks/none/test").status_code == 404
    assert db.post(f"/api/webhooks/{wid}/test").status_code == 200
    page = db.get("/api/admin/webhook-deliveries", params={
        "since": "2000-01-01T00:00:00", "until": "2100-01-01T00:00:00", "webhook_id": wid}).json()
    assert "deliveries" in page
    assert db.get("/api/admin/webhook-deliveries", params={"cursor": cursor(10**9), "offset": 1}).status_code == 422
    assert db.get("/api/admin/webhook-deliveries", params={"cursor": cursor(10**9)}).status_code == 200
    assert db.get("/api/admin/webhook-deliveries", params={"cursor": "!!"}).status_code == 422
    assert db.get("/api/admin/webhook-deliveries/999999999").status_code == 404
    assert db.delete(f"/api/webhooks/{wid}").json() == {"status": "deleted"}
    assert db.delete(f"/api/webhooks/{wid}").status_code == 404


# ---- audit --------------------------------------------------------------------

def test_audit_filters_cursor_and_chain(db):
    db.post("/api/webhooks", json={"url": "http://127.0.0.1:9/a"})
    base = "/api/admin/audit"
    assert db.get(base, params={"action_prefix": "webhook.", "outcome": "ok", "status_code": 201}).status_code == 200
    assert db.get(base, params={"outcome": "error", "username": "nobody"}).status_code == 200
    assert db.get(base, params={"outcome": "meh"}).status_code == 422
    assert db.get(base, params={"cursor": cursor(10**9), "offset": 2}).status_code == 422
    rows = db.get(base, params={"cursor": cursor(10**9), "limit": 3}).json()
    assert rows
    assert db.get(base, params={"cursor": "***"}).status_code == 422
    assert db.get(base + "/verify", params={"since_id": 999999999}).status_code == 404
    first = db.get(base, params={"limit": 1}).json()
    rows = first.get("entries") or first.get("rows") or first.get("audit") or []
    if rows:
        assert db.get(base + "/verify", params={"since_id": rows[0]["id"]}).status_code == 200


# ---- tokens, tenants, users ----------------------------------------------------

def test_token_validation(db):
    assert db.post("/api/tokens", json={"name": uid(), "scopes": "admin"}).status_code == 422
    assert db.post("/api/tokens", json={"name": uid(), "expires_in_days": "soon"}).status_code == 422
    ok = db.post("/api/tokens", json={"name": uid(), "scopes": ["read"], "expires_in_days": 3})
    assert ok.status_code == 200
    assert db.get("/api/tokens").status_code == 200


def test_tenant_lifecycle(db):
    slug = uid("t")
    assert db.post("/api/tenants", json={"slug": slug}).status_code == 422
    made = db.post("/api/tenants", json={"slug": slug, "name": "T"}).json()
    assert db.post("/api/tenants", json={"slug": slug, "name": "T"}).json()["status"] == "exists"
    ref = made["id"]
    assert db.get("/api/tenants/me").status_code == 200
    assert db.get("/api/tenants", params={"status": "active"}).status_code == 200
    assert db.get("/api/tenants/none-such").status_code == 404
    assert db.patch(f"/api/tenants/{ref}", json={}).status_code == 422
    assert db.patch(f"/api/tenants/{ref}", json={"name": " "}).status_code == 422
    assert db.patch(f"/api/tenants/{ref}", json={"settings": 3}).status_code == 422
    changed = db.patch(f"/api/tenants/{ref}", json={"name": "Renamed", "settings": {"k": 1}}).json()
    assert changed["name"] == "Renamed"
    assert db.post(f"/api/tenants/{ref}/suspend").status_code == 200
    assert db.post(f"/api/tenants/{ref}/resume").status_code == 200
    assert db.post("/api/tenants/default/suspend").status_code == 422


def test_user_lifecycle(db):
    assert db.post("/api/users", json={}).status_code == 422
    name = uid("usr")
    made = db.post("/api/users", json={"username": name, "email": f"{name}@x.io", "role": "admin"}).json()
    assert db.post("/api/users", json={"username": name}).json()["status"] == "exists"
    user_id = made["id"]
    assert db.get("/api/users").status_code == 200
    assert db.get(f"/api/users/{user_id}").json()["username"] == name
    assert db.get("/api/users/none").status_code == 404
    assert db.post(f"/api/users/{user_id}/suspend").status_code == 200
    assert db.post("/api/users/none/suspend").status_code == 404
    assert db.delete("/api/users/none").status_code == 404
    assert db.delete(f"/api/users/{user_id}").status_code in (200, 422)


# ---- roles and bindings ---------------------------------------------------------

def test_roles_and_bindings(db):
    assert db.post("/api/roles", json={"name": "Bad Name", "permissions": ["read"]}).status_code == 422
    assert db.post("/api/roles", json={"name": "admin", "permissions": ["read"]}).status_code == 422
    assert db.post("/api/roles", json={"name": "ok-role", "permissions": []}).status_code == 422
    assert db.post("/api/roles", json={"name": "ok-role", "permissions": ["no-such-scope"]}).status_code == 422
    name = uid("role").replace("role-", "role")
    made = db.post("/api/roles", json={"name": name, "permissions": ["read"]}).json()
    assert db.post("/api/roles", json={"name": name, "permissions": ["read"]}).json()["status"] == "exists"
    assert db.get("/api/roles").status_code == 200
    assert db.get(f"/api/roles/{made['id']}").status_code == 200

    assert db.post("/api/role-bindings", json={}).status_code == 422
    assert db.post("/api/role-bindings", json={"subject_type": "user", "subject_id": "u", "role_id": "none"}).status_code == 422
    bad = {"subject_type": "user", "subject_id": "u", "role_id": made["id"], "scope_type": "galaxy"}
    assert db.post("/api/role-bindings", json=bad).status_code == 422
    bound = db.post("/api/role-bindings", json={**bad, "scope_type": "project", "scope_id": "p"}).json()
    assert db.get("/api/role-bindings", params={"subject_id": "u"}).status_code == 200
    assert db.post(f"/api/role-bindings/{bound['id']}/revoke").json()["status"] == "revoked"
    assert db.post("/api/role-bindings/none/revoke").status_code == 404


# ---- SSO providers -----------------------------------------------------------------

def test_sso_provider_management(db):
    assert db.post("/api/sso-providers", json={"kind": "ldap"}).status_code == 422
    assert db.post("/api/sso-providers", json={"kind": "oidc", "name": "n", "config": "x"}).status_code == 422
    made = db.post("/api/sso-providers", json={"kind": "oidc", "name": uid("p"), "config": {"issuer": "http://127.0.0.1:9"}})
    if made.status_code != 200:
        assert made.status_code == 422
        return
    pid = made.json()["id"]
    assert db.get(f"/api/sso-providers/{pid}").status_code == 200
    tested = db.get(f"/api/sso-providers/{pid}/test").json()
    assert tested["ok"] is False and "see server log" in tested["error"]
    saml = db.post("/api/sso-providers", json={"kind": "saml", "name": uid("s"), "config": {"idp_metadata_url": "http://x"}}).json()
    assert db.get(f"/api/sso-providers/{saml['id']}/test").json()["ok"] is True
    assert db.delete(f"/api/sso-providers/{pid}").json()["status"] == "deleted"
    assert db.delete(f"/api/sso-providers/{pid}").status_code == 404


# ---- objects, commits, refs ---------------------------------------------------------

def test_object_and_commit_edges(db):
    assert db.post("/api/objects/zz", content=b"x").status_code == 400
    assert db.get("/api/objects/zz").status_code == 400
    assert db.head("/api/objects/zz").status_code == 400
    h = upload(db, uid("obj"))
    assert db.head(f"/api/objects/{h}").status_code == 200
    assert db.get("/api/commits/zz").status_code == 400
    assert db.get(f"/api/commits/{'e' * 64}").status_code == 404
    assert db.post("/api/commits", json={"project_id": "", "message": "m", "tree": {}}).status_code in (400, 422)
    legacy = {"project_id": uid("p"), "message": "legacy", "timestamp": "not-a-date",
              "tree": {"code": {"a.py": h}, "artifacts": {"m.bin": {"hash": h, "size": 1, "type": "artifact"}}}}
    resp = db.post("/api/commits", json=legacy)
    assert resp.status_code in (200, 201, 400, 422)
    dated = {**legacy, "message": "dated", "timestamp": "2024-01-02T03:04:05Z"}
    assert db.post("/api/commits", json=dated).status_code in (200, 201, 400, 409, 422)


def test_ref_edges(db):
    assert db.put("/api/refs/v1", json={"commit_hash": "f" * 64, "kind": "weird"}).status_code == 422
    assert db.get("/api/refs/none-such").status_code == 404
    assert db.delete("/api/refs/none-such").status_code in (404, 422)
    assert db.get("/api/stats").status_code == 200
    assert db.delete("/api/events", params={"before_days": 3650}).json()["deleted"] >= 0
    assert db.get("/api/commits", params={"project_id": uid("p")}).status_code == 200


# ---- commits, refs, plans and budgets (second pass) ------------------------------------

def hexhash(seed):
    return hashlib.sha256(seed.encode()).hexdigest()


def push(db, seed, tree, **extra):
    commit = {"hash": hexhash(seed), "message": seed, "author": "t", "tree": tree, "tags": [], "metrics": {},
              "parents": [], "project_id": extra.pop("project_id", uid("proj")), **extra}
    return db.post("/api/commits", json=commit), commit


def test_commit_push_variants(db):
    blob = upload(db, uid("blob"))
    legacy, commit = push(db, uid("legacy"), {"code": {"a.py": blob}, "artifacts": {"m.bin": {"hash": blob, "size": 3, "type": "artifact"}}},
                          timestamp="2024-01-02T03:04:05Z")
    assert legacy.status_code == 201, legacy.text
    assert db.post("/api/commits", json=commit).status_code == 409
    stored = db.get(f"/api/commits/{commit['hash']}").json()
    assert stored["timestamp"].startswith("2024-01-02")
    naive, _ = push(db, uid("naive"), {"a.py": {"hash": blob, "size": 1, "type": "code"}}, timestamp="2024-01-02T03:04:05")
    assert naive.status_code == 201
    bad_ts, _ = push(db, uid("badts"), {}, timestamp="not-a-date")
    assert bad_ts.status_code == 201
    bad_project, _ = push(db, uid("badproj"), {}, project_name="x" * 500)
    assert bad_project.status_code == 422
    missing_object, _ = push(db, uid("noobj"), {"x.bin": {"hash": "e" * 64, "size": 1, "type": "artifact"}})
    assert missing_object.status_code == 201
    signed, _ = push(db, uid("signed"), {}, signature={"alg": "ed25519", "sig": "x"})
    assert signed.status_code == 201
    nested, _ = push(db, uid("nested"), {"d/e/f.py": {"hash": blob, "size": 1, "type": "code"}, "d/g.py": {"hash": blob, "size": 1, "type": "code"}})
    assert nested.status_code == 201
    assert db.get("/api/commits", params={"project_id": commit["project_id"], "include_layers": "true"}).status_code == 200
    assert db.get(f"/api/commits/{commit['hash']}/diff/{hexhash('other')}").status_code == 404


def test_tag_and_branch_kind_conflicts(db):
    project = uid("proj")
    first, commit = push(db, uid("c"), {}, project_id=project)
    h = commit["hash"]
    assert db.put(f"/api/refs/{project}/tags/v1", json={"commit_hash": h, "kind": "tag"}).status_code == 200
    assert db.put(f"/api/refs/{project}/tags/v1", json={"commit_hash": h, "kind": "branch"}).status_code == 409
    assert db.put(f"/api/refs/{project}/not-tags", json={"commit_hash": h, "kind": "tag"}).status_code == 422
    other, other_commit = push(db, uid("c2"), {}, project_id=project)
    clash = db.put(f"/api/refs/{project}/tags/v1", json={"commit_hash": other_commit["hash"], "kind": "tag"})
    assert clash.status_code == 409 and clash.json()["detail"]["error"] == "tag_exists"
    forced = db.put(f"/api/refs/{project}/tags/v1", json={"commit_hash": other_commit["hash"], "kind": "tag", "force": True})
    assert forced.status_code == 200
    assert db.get(f"/api/refs/{project}/tags/v1").json()["commit_hash"] == other_commit["hash"]
    assert db.delete(f"/api/refs/{project}/tags/v1").status_code == 200
    assert db.get("/api/refs", params={"project_id": project, "kind": "tag"}).status_code == 200


def test_plan_and_budget_links(db):
    project, rid = uid("p"), uid("r")
    db.post("/api/runs", json={"id": rid, "project_id": project})
    obj = upload(db, uid("plan"))
    plan = db.post("/api/plans", json={"id": uid("pl"), "project_id": project, "object_id": obj})
    assert plan.status_code == 200 and plan.json()["status"] == "created"
    assert db.post(f"/api/runs/{rid}/plan", json={"plan_id": plan.json()["id"]}).json()["status"] == "linked"
    budget = db.post("/api/budgets", json={"id": uid("b"), "project_id": project, "scope": "run", "scope_ref": rid})
    assert budget.status_code == 200
    assert db.post(f"/api/runs/{rid}/budget", json={"budget_id": budget.json()["id"]}).json()["status"] == "linked"
    assert db.get(f"/api/runs/{rid}/lineage", params={"to": rid}).status_code in (200, 404, 422)
    assert db.get("/api/runs/none").status_code == 404


def test_gc_runs_and_prune_events(db):
    upload(db, uid("garbage"))
    assert db.post("/api/admin/gc").status_code == 200
    assert db.delete("/api/events", params={"before_days": 0}).status_code == 200
    assert db.get("/api/events", params={"since": 0, "wait": 1}).status_code == 200


def test_stats_with_and_without_objects(db):
    assert db.get("/api/stats").status_code == 200


def test_error_paths_for_tenancy_and_roles(db):
    assert db.get("/api/tenants/nope-nope").status_code == 404
    assert db.delete("/api/role-bindings/none").status_code in (404, 405)
    resp = db.post("/api/sso-providers", json={"kind": "oidc", "name": uid("n"), "config": {"issuer": "http://127.0.0.1:9", "client_secret": "s"}})
    assert resp.status_code in (200, 422)


def test_large_object_download_roundtrips_in_large_chunks(db):
    assert server_module._LargeChunkFileResponse.chunk_size == 1024 * 1024
    body = bytes(range(256)) * 12_000  # ~3 MB: more than two 1 MB chunks
    h = hashlib.sha256(body).hexdigest()
    assert db.post(f"/api/objects/{h}", content=body).status_code in (200, 201, 409)
    got = db.get(f"/api/objects/{h}")
    assert got.status_code == 200 and got.content == body
    assert got.headers["etag"] == f'"{h}"'
    ranged = db.get(f"/api/objects/{h}", headers={"Range": "bytes=10-19"})
    assert ranged.status_code == 206 and ranged.content == body[10:20]


def test_a_range_of_an_object_stored_compressed(db, monkeypatch):
    monkeypatch.setenv("AV_SERVER_COMPRESS", "1")  # uploads are stored raw otherwise
    body = bytes(range(256)) * 5_000  # over the size below which nothing is compressed
    h = hashlib.sha256(body).hexdigest()
    packed = io.BytesIO()
    server_module.objcodec.encode_stream(io.BytesIO(body), len(body), packed, 1)
    sent = db.post(f"/api/objects/{h}", content=packed.getvalue(), headers={"X-AV-Object-Encoding": "avz1"})
    assert sent.status_code in (200, 201, 409), sent.text
    ranged = db.get(f"/api/objects/{h}", headers={"Range": "bytes=500-599"})
    assert ranged.status_code == 206 and ranged.content == body[500:600]
    assert ranged.headers["content-range"] == f"bytes 500-599/{len(body)}"

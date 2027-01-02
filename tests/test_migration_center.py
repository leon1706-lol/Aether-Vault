# ruff: noqa: F811 -- pytest fixtures imported from other test modules
"""Organisation migration: jobs are approved, leased to one worker at a time, run in their window and stay in their tenant."""
from __future__ import annotations

import json

from datetime import datetime, timedelta

import pytest
from test_server import client, db, protected_token, tenancy_enforced, two_tenants  # noqa: F401

from python.av_areas.integrations.server.routes import migration as migration_routes
from python.av_server import server as server_module

NOW = datetime(2026, 1, 5, 12, 0, 0)


@pytest.fixture
def clock(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr(migration_routes, "utcnow_naive", lambda: state["now"])
    monkeypatch.delenv("AV_MIGRATION_FOUR_EYES", raising=False)
    return state


def batch(db, headers=None, **more):
    made = db.post("/api/migration/batches", json={"name": "move", **more}, headers=headers or {})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def job(db, batch_id, headers=None, approve=True, **more):
    body = {"batch": batch_id, "source": "git:https://example.invalid/a.git", "target_project": "proj-a",
            "plan": {"files": 3}, **more}
    made = db.post("/api/migration/jobs", json=body, headers=headers or {})
    assert made.status_code == 201, made.text
    found = made.json()
    if approve:
        done = db.post(f"/api/migration/jobs/{found['id']}/approve", json={"plan_hash": found["plan_hash"]},
                       headers=headers or {})
        assert done.status_code == 200, done.text
        found = done.json()
    return found


def lease(db, worker="w1", headers=None):
    got = db.post("/api/migration/lease", json={"worker": worker}, headers=headers or {})
    assert got.status_code == 200, got.text
    return got.json()


def test_a_job_goes_from_approval_to_its_report(db, clock):
    added = db.post("/api/migration/connections", json={"name": "git1", "kind": "git", "url": "https://x", "secret": "s3cret"})
    assert added.status_code == 201
    assert db.post("/api/migration/connections", json={"name": "git1", "kind": "git"}).status_code == 409
    assert db.post("/api/migration/connections", json={"name": "bad", "kind": "git", "secret": 5}).status_code == 422
    assert db.post("/api/migration/connections", json={"name": "bad", "kind": "git", "options": [1]}).status_code == 422
    listed = db.get("/api/migration/connections")
    assert listed.json()[0]["has_secret"] is True and "s3cret" not in listed.text

    found = job(db, batch(db), connection="git1", approve=False, repeat_minutes=60)
    assert found["state"] == "awaiting_approval" and lease(db) == {"job": None}
    assert db.post(f"/api/migration/jobs/{found['id']}/approve", json={"plan_hash": "0" * 64}).status_code == 409
    approved = db.post(f"/api/migration/jobs/{found['id']}/approve", json={"plan_hash": found["plan_hash"]}).json()
    assert approved["approved"] and approved["state"] == "approved"
    assert db.post(f"/api/migration/jobs/{found['id']}/approve", json={"plan_hash": found["plan_hash"]}).status_code == 409

    taken = lease(db)
    assert taken["connection"]["secret"] == "s3cret" and taken["job"]["attempts"] == 1
    assert lease(db, "w2") == {"job": None}
    assert lease(db)["job"]["id"] == found["id"], "the holder renews"
    assert db.post(f"/api/migration/jobs/{found['id']}/change", json={"owner": "x"}).status_code == 409
    url = f"/api/migration/jobs/{found['id']}"
    assert db.post(url + "/progress", json={"worker": "w2", "progress": {}}).status_code == 409
    assert db.post(url + "/progress", json={"worker": "w1", "progress": {"files": 1}}).status_code == 200
    assert db.post(url + "/report", json={"worker": "w1", "outcome": "maybe"}).status_code == 422
    done = db.post(url + "/report", json={"worker": "w1", "outcome": "finished", "report": {"files": 3}}).json()
    assert done["state"] == "finished" and done["report"] == {"files": 3}

    assert lease(db) == {"job": None}
    clock["now"] = NOW + timedelta(minutes=61)
    assert lease(db)["job"]["attempts"] == 1, "a repeating job runs again"
    shown = db.get(url).json()
    assert [e["kind"] for e in shown["events"]][:3] == ["job.create", "job.approve", "job.lease"]
    assert "s3cret" not in db.get(url).text
    kinds = [e["kind"] for e in db.get("/api/events?since=0").json()["events"]]
    assert "migration.finished" in kinds
    assert db.delete("/api/migration/connections/git1").json() == {"removed": "git1"}
    assert db.delete("/api/migration/connections/git1").status_code == 404


def test_a_lost_worker_is_replaced_and_attempts_are_counted(db, clock):
    found = job(db, batch(db))
    assert lease(db)["job"]["worker"] == "w1"
    for attempt in range(2, migration_routes.MAX_ATTEMPTS + 1):
        clock["now"] += timedelta(seconds=migration_routes.LEASE_SECONDS + 1)
        assert lease(db, f"w{attempt}")["job"]["attempts"] == attempt
    assert db.post(f"/api/migration/jobs/{found['id']}/report",
                   json={"worker": "w1", "outcome": "finished"}).status_code == 409
    clock["now"] += timedelta(seconds=migration_routes.LEASE_SECONDS + 1)
    assert lease(db, "last") == {"job": None}
    assert db.get(f"/api/migration/jobs/{found['id']}").json()["state"] == "failed"
    assert db.post(f"/api/migration/jobs/{found['id']}/retry").json()["attempts"] == 0
    assert lease(db, "last")["job"]["attempts"] == 1
    assert db.post(f"/api/migration/jobs/{found['id']}/cancel").json()["state"] == "cancelled"
    assert db.post(f"/api/migration/jobs/{found['id']}/cancel").status_code == 409


def test_windows_and_parallel_limits(db, clock):
    night = batch(db, window_start="22:00", window_end="02:00", max_parallel=1)
    job(db, night, source="a")
    job(db, night, source="b")
    assert lease(db) == {"job": None}
    clock["now"] = NOW.replace(hour=23)
    assert lease(db, "w1")["job"]["source"] == "a"
    assert lease(db, "w2") == {"job": None}, "only one of this batch at a time"
    shown = db.get("/api/migration/batches").json()[0]
    assert shown["window_start"] == "22:00" and shown["jobs"] == {"running": 1, "approved": 1}
    for bad in ({"window_start": "25:00", "window_end": "01:00"}, {"window_start": "01:00"},
                {"window_start": "01:00", "window_end": "01:00"}, {"max_parallel": 0}):
        assert db.post("/api/migration/batches", json={"name": "x", **bad}).status_code == 422


def test_a_changed_plan_loses_its_approval_and_rejection(db, clock):
    found = job(db, batch(db))
    url = f"/api/migration/jobs/{found['id']}"
    same = db.post(url + "/change", json={"plan": {"files": 3}, "owner": "ann"}).json()
    assert same["approved"] and same["state"] == "approved" and same["owner"] == "ann"
    changed = db.post(url + "/change", json={"plan": {"files": 4}}).json()
    assert not changed["approved"] and changed["state"] == "awaiting_approval" and changed["approved_by"] is None
    assert db.post(url + "/reject").json()["state"] == "rejected"
    assert db.post(url + "/retry").status_code == 409
    assert db.get("/api/migration/jobs?state=rejected").json()[0]["id"] == found["id"]
    assert db.get(f"/api/migration/jobs?batch={found['batch']}").json()
    assert db.get("/api/migration/jobs/job-none").status_code == 404
    assert db.post("/api/migration/jobs", json={"batch": "none", "source": "a", "target_project": "p"}).status_code == 404
    body = {"batch": found["batch"], "source": "a", "target_project": "p"}
    assert db.post("/api/migration/jobs", json={**body, "connection": "none"}).status_code == 422
    assert db.post("/api/migration/jobs", json={**body, "repeat_minutes": 1}).status_code == 422
    assert db.post("/api/migration/jobs", json={**body, "plan": {"x": "y" * 1_000_001}}).status_code == 422


def test_refusals_and_a_vanished_connection(db, clock):
    assert db.post("/api/migration/connections", json={"name": "c", "kind": "git"}).status_code == 201
    found = job(db, batch(db), connection="c", approve=False)
    url = f"/api/migration/jobs/{found['id']}"
    assert db.post(url + "/change", json={"owner": "bo"}).json()["owner"] == "bo"
    assert db.post(url + "/approve", json={"plan_hash": found["plan_hash"]}).status_code == 200
    assert db.delete("/api/migration/connections/c").status_code == 200
    assert lease(db)["connection"] is None


def test_identities_and_scopes(db, clock, protected_token, monkeypatch):
    admin = {"Authorization": f"Bearer {protected_token}"}
    body = {"source": "github", "foreign_user": "octo", "username": "ann"}
    assert db.post("/api/migration/identities", json=body, headers=admin).status_code == 201
    assert db.post("/api/migration/identities", json={**body, "username": "bo"}, headers=admin).status_code == 201
    assert db.get("/api/migration/identities", headers=admin).json()[0]["username"] == "bo"
    server_module._AUTH_USERS["reader"] = {"token": "read-only-token", "scopes": ["read"]}
    try:
        headers = {"Authorization": "Bearer read-only-token"}
        for method, url in (("post", "/api/migration/connections"), ("post", "/api/migration/batches"),
                            ("post", "/api/migration/jobs"), ("post", "/api/migration/lease"),
                            ("post", "/api/migration/identities")):
            assert getattr(db, method)(url, json={}, headers=headers).status_code == 403, url
        assert db.get("/api/migration/connections", headers=headers).status_code == 403
        assert db.get("/api/migration/jobs", headers=headers).status_code == 200
        line = {"event": "installed", "plugin": "demo"}
        assert db.post("/api/store/events", json=line, headers=headers).status_code == 403
    finally:
        server_module._AUTH_USERS.pop("reader", None)
    monkeypatch.setenv("AV_MIGRATION_FOUR_EYES", "1")
    found = job(db, batch(db, admin), headers=admin, approve=False)
    own = db.post(f"/api/migration/jobs/{found['id']}/approve", json={"plan_hash": found["plan_hash"]}, headers=admin)
    assert own.status_code == 403 and "policy_denied" in own.text


def test_another_tenant_sees_and_leases_nothing(db, clock, tenancy_enforced, two_tenants, monkeypatch):
    monkeypatch.setattr(migration_routes.authz, "has_scope", lambda scopes, required: True)  # isolation alone is tested here
    a, b = two_tenants["headers_a"], two_tenants["headers_b"]
    assert db.post("/api/migration/connections", json={"name": "c", "kind": "git", "secret": "s"}, headers=a).status_code == 201
    mine = batch(db, a)
    found = job(db, mine, headers=a, connection="c")
    for url in ("/api/migration/connections", "/api/migration/batches", "/api/migration/jobs"):
        assert db.get(url, headers=b).json() == []
    assert db.get(f"/api/migration/jobs/{found['id']}", headers=b).status_code == 404
    assert db.post(f"/api/migration/jobs/{found['id']}/cancel", headers=b).status_code == 404
    assert lease(db, "w1", b) == {"job": None}
    body = {"batch": mine, "source": "a", "target_project": "p"}
    assert db.post("/api/migration/jobs", json=body, headers=b).status_code == 404
    assert lease(db, "w1", a)["job"]["id"] == found["id"]


def test_alerts_metrics_and_conflicts(db, clock, monkeypatch):
    sent = []

    async def notify(_db, _tenant, project, kind, text):
        sent.append((kind, project, text))
        return 1

    monkeypatch.setattr(migration_routes.alerts, "notify", notify)
    where = batch(db)
    one = job(db, where)
    two = job(db, where, target_project="proj-b")
    lease(db)
    url = f"/api/migration/jobs/{one['id']}/report"
    db.post(url, json={"worker": "w1", "outcome": "finished", "report": {"conflicts": 2, "open": ["a", "b", "c"]}})
    clock["now"] = NOW + timedelta(seconds=30)
    text = db.get("/api/metrics").text
    assert 'av_migration_jobs{state="finished"} 1' in text and 'av_migration_jobs{state="approved"} 1' in text
    assert "av_migration_sync_conflicts 1" in text and "av_migration_waiting_seconds 30" in text
    lease(db)
    db.post(f"/api/migration/jobs/{two['id']}/report", json={"worker": "w1", "outcome": "failed", "report": {}})
    assert [(kind, project) for kind, project, _ in sent] == [
        ("migration_approval", "proj-a"), ("migration_approval", "proj-b"), ("migration_finished", "proj-a"),
        ("sync_conflict", "proj-a"), ("migration_failed", "proj-b")]
    assert "3 points are still open" in sent[2][2]



def signed(tmp_path, **facts):
    from av_core import signing
    from av_integrations.migration import certificate as made
    from av_integrations.migration.manifest import Manifest

    keys = tmp_path / "keys"
    if not signing.has_signing_key(keys):
        signing.generate_keypair(keys)
    answer = {"done": 1, "total": 1}
    return made.build({"state": "finalised", "source": {"platform": "git", "address": "a"}, "target": {"commits": 1},
                       "plan_hash": "p", "options": {}, "versions": {}, "times": {}, "approvals": [], "conversions": {},
                       "hash_methods": [], "checked_how": "test", "open": [], "exceptions": [], "transfer": answer,
                       "verification": answer, "meaning": answer, **facts}, Manifest(), signer="ann", keys=keys)


def test_certificates_are_kept_only_when_they_hold(db, clock, tmp_path):
    good = signed(tmp_path)
    one = job(db, batch(db, max_parallel=4))
    two = job(db, batch(db, max_parallel=4), target_project="proj-b")
    lease(db)
    lease(db, "w2")
    changed = {**good, "body": {**good["body"], "result": "complete_with_exceptions"}}
    done = db.post(f"/api/migration/jobs/{one['id']}/report",
                   json={"worker": "w1", "outcome": "finished", "report": {"commits": 1, "certificate": good}})
    assert done.json()["report"] == {"commits": 1}, "the certificate is kept on its own"
    db.post(f"/api/migration/jobs/{two['id']}/report",
            json={"worker": "w2", "outcome": "finished", "report": {"certificate": changed}})
    listed = db.get("/api/migration/certificates").json()
    assert [(c["project"], c["result"]) for c in listed] == [("proj-a", "complete")]
    shown = db.get(f"/api/migration/certificates/{listed[0]['id']}").json()
    assert shown["certificate"] == good and shown["job"] == one["id"]
    assert db.get("/api/migration/certificates/nope").status_code == 404
    kinds = [e["kind"] for e in db.get(f"/api/migration/jobs/{two['id']}").json()["events"]]
    assert "certificate.refused" in kinds
    # the same certificate sent again is one row
    db.post("/api/migration/jobs", json={"batch": one["batch"], "source": "x", "target_project": "proj-a"})
    assert len(db.get("/api/migration/certificates").json()) == 1


def test_what_a_client_did_with_a_plugin_is_in_the_audit_log(db, clock):
    line = {"event": "installed", "plugin": "demo", "version": "1.0.0"}
    assert db.post("/api/store/events", json=line).status_code == 201
    assert db.post("/api/store/events", json={**line, "event": "made-up"}).status_code == 422
    found = db.get("/api/admin/audit", params={"action": "plugin.installed"}).json()
    assert "demo" in json.dumps(found)


def test_reporting_a_plugin_needs_write(db, clock, monkeypatch):
    from types import SimpleNamespace

    from python.av_server import store_routes

    monkeypatch.setattr(store_routes, "authz", SimpleNamespace(has_scope=lambda scopes, needed: False))
    answer = db.post("/api/store/events", json={"event": "installed", "plugin": "demo"})
    assert answer.status_code == 403 and "write is required" in answer.text


def test_a_connection_limits_its_jobs_across_batches(db, clock):
    body = {"name": "hub", "kind": "git", "options": {"max_parallel": 1}}
    assert db.post("/api/migration/connections", json=body).status_code == 201
    assert db.post("/api/migration/connections",
                   json={**body, "name": "bad", "options": {"max_parallel": 0}}).status_code == 422
    first = job(db, batch(db), source="a", connection="hub")
    job(db, batch(db), source="b", connection="hub", target_project="proj-b")
    assert lease(db, "w1")["job"]["id"] == first["id"]
    assert lease(db, "w2") == {"job": None}
    assert lease(db, "w1")["job"]["id"] == first["id"], "its own holder may go on"


def test_fifty_small_jobs_finish_before_one_of_a_terabyte(db, clock):
    moving = batch(db, max_parallel=64)
    big = job(db, moving, source="big", target_project="big", plan={"bytes": 10**12})
    for number in range(50):
        job(db, moving, source=f"small-{number}", target_project=f"p{number}", plan={"bytes": 1000 + number})
    order = [lease(db, f"w{number}")["job"]["id"] for number in range(51)]
    assert order[-1] == big["id"] and len(set(order)) == 51


def test_a_company_limits_its_running_jobs(db, clock):
    from test_migration_org import set_rules

    for number in range(3):
        job(db, batch(db), source=str(number), target_project=f"p{number}")
    set_rules(db, {"max_jobs": 2})
    assert lease(db, "w1")["job"] and lease(db, "w2")["job"]
    assert lease(db, "w3") == {"job": None}
    assert lease(db, "w1")["job"], "its own holder may go on"

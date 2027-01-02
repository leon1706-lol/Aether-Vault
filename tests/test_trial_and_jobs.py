"""The trial clock from day 0 to the deletion of cloud data, the storage quota, the job loop and audit pruning."""
import asyncio
import hashlib
from datetime import timedelta

import pytest

from test_accounts import PASSWORD, api, bearer, deliver, inbox, sql  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from python.av_engine import device  # noqa: E402
from python.av_areas.accounts.server import trials  # noqa: E402
from python.av_server import jobs, plan_state  # noqa: E402
from python.av_server.database import system_session_factory  # noqa: E402
from python.av_server.models import utcnow_naive  # noqa: E402

HASHES = {"machine_hash": "a" * 64, "mac_hash": "b" * 64}


@pytest.fixture
def cloud(api, inbox, tenancy_enforced, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AV_EDITION", "cloud")
    plan_state.forget()
    yield api
    plan_state.forget()


def member(cloud, email, verified=True):
    cloud.fresh()
    assert cloud.post("/api/account/signup", json={"email": email, "password": PASSWORD}).status_code == 200
    if verified:
        sql(f"UPDATE accounts SET email_verified_at = now() WHERE email = '{email}'")
    return cloud.post("/api/account/login", json={"login": email, "password": PASSWORD}).json()


def on_clock(cloud, call, days=0, commit=True):
    async def run():
        async with system_session_factory() as session:
            session.info["bypass_rls"] = True
            result = await call(session, utcnow_naive() + timedelta(days=days))
            if commit:
                await session.commit()
            return result

    plan_state.forget()
    return cloud.portal.call(run)


def push(cloud, tokens, data: bytes):
    plan_state.forget()
    return cloud.post(f"/api/objects/{hashlib.sha256(data).hexdigest()}", content=data, headers=bearer(tokens))


def test_a_trial_needs_a_proven_address_and_a_readable_unused_device(cloud):
    one = member(cloud, "one@example.org", verified=False)
    assert push(cloud, one, b"x").json()["detail"] == {"error": "plan_required", "reason": "no_plan"}
    assert cloud.post("/api/account/trial", json=HASHES, headers=bearer(one)).json()["detail"]["error"] == "email_not_verified"
    sql("UPDATE accounts SET email_verified_at = now()")
    for bad in ({}, {"machine_hash": "not a hash"}):
        assert cloud.post("/api/account/trial", json=bad, headers=bearer(one)).status_code == 422
    assert cloud.post("/api/account/trial", json=HASHES, headers=bearer(one)).status_code == 200
    assert cloud.post("/api/account/trial", json=HASHES, headers=bearer(one)).status_code == 403
    two = member(cloud, "two@example.org")
    for used in (HASHES, {"machine_hash": "a" * 64}, {"mac_hash": "b" * 64}):
        assert cloud.post("/api/account/trial", json=used, headers=bearer(two)).json()["detail"]["error"] == "trial_already_used"
    status = cloud.get("/api/account/trial", headers=bearer(one)).json()
    assert status["plan"] == "team" and status["days_left"] == 14 and status["read_only"] is False


def test_the_trial_clock_from_day_0_to_104(cloud, inbox):  # noqa: F811
    tokens = member(cloud, "one@example.org")
    assert cloud.post("/api/account/trial", json=HASHES, headers=bearer(tokens)).status_code == 200
    tenant = tokens["workspace"]
    assert cloud.get("/api/account/me", headers=bearer(tokens)).json()["workspaces"][0]["plan"] == "team"
    assert push(cloud, tokens, b"model").status_code == 201
    assert on_clock(cloud, trials.remind, 9) == 0
    assert on_clock(cloud, trials.remind, 10) == 1
    assert on_clock(cloud, trials.remind, 10) == 0
    assert on_clock(cloud, trials.remind, 13) == 1

    on_clock(cloud, trials.refresh_states, 15)
    sql("UPDATE trials SET started_at = started_at - interval '15 days', ends_at = ends_at - interval '15 days'")
    tokens = cloud.post("/api/account/login", json={"login": "one@example.org", "password": PASSWORD}).json()
    refused = push(cloud, tokens, b"another")
    assert refused.status_code == 403 and refused.json()["detail"] == {"error": "plan_required", "reason": "trial_ended"}
    digest = hashlib.sha256(b"model").hexdigest()
    assert cloud.get(f"/api/objects/{digest}", headers=bearer(tokens)).status_code in (200, 404)  # reading stays open
    assert cloud.get("/api/commits", headers=bearer(tokens)).status_code == 200

    purge = lambda s, now: trials.expire_cloud_data(s, server_module.storage.objects_dir, now)  # noqa: E731
    assert on_clock(cloud, purge, 40) == []  # day 55: nothing due yet
    assert on_clock(cloud, purge, 59) == []  # 30 days before
    assert on_clock(cloud, purge, 82) == []  # 7 days before
    assert on_clock(cloud, purge, 88) == []  # 1 day before
    assert sql(f"SELECT count(*) FROM objects WHERE tenant_id = '{tenant}'")[0][0] == 1
    assert on_clock(cloud, purge, 90) == [tenant]
    assert sql(f"SELECT count(*) FROM objects WHERE tenant_id = '{tenant}'")[0][0] == 0
    assert on_clock(cloud, purge, 91) == []
    deliver(cloud)
    mails = [body for to, body in inbox.messages if to == "one@example.org" and "deleted" in body]
    assert len(mails) == 3


def test_a_late_purge_still_waits_a_day_after_the_last_warning(cloud):
    tokens = member(cloud, "one@example.org")
    cloud.post("/api/account/trial", json=HASHES, headers=bearer(tokens))
    purge = lambda s, now: trials.expire_cloud_data(s, None, now)  # noqa: E731
    assert on_clock(cloud, purge, 500) == []  # all three warnings at once, nothing deleted
    assert on_clock(cloud, purge, 500) == []
    assert on_clock(cloud, purge, 502) == [tokens["workspace"]]


def test_nothing_is_deleted_outside_the_cloud(api):  # noqa: F811
    async def purge(session, now):
        return await trials.expire_cloud_data(session, None, now)

    assert on_clock(api, purge, 500) == []


def test_parallel_uploads_cannot_pass_the_quota_together(cloud, monkeypatch):
    tokens = member(cloud, "one@example.org")
    cloud.post("/api/account/trial", json=HASHES, headers=bearer(tokens))
    original = plan_state._storage_limit
    monkeypatch.setattr(plan_state, "_storage_limit", lambda *a: 2500 if original(*a) else 0)
    plan_state.forget()

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda i: push(cloud, tokens, bytes([i]) * 1000).status_code, range(8)))
    assert sorted(codes) == [201, 201] + [403] * 6
    tenant = tokens["workspace"]
    assert sql(f"SELECT bytes FROM tenant_usage WHERE tenant_id = '{tenant}'")[0][0] == 2000
    stored = [i for i in range(8) if codes[i] == 201][0]
    assert push(cloud, tokens, bytes([stored]) * 1000).status_code in (403, 409)
    assert sql(f"SELECT bytes FROM tenant_usage WHERE tenant_id = '{tenant}'")[0][0] == 2000
    assert push(cloud, tokens, b"y" * 9000).json()["detail"]["reason"] == "storage_full"


def test_each_job_runs_once_per_period_even_with_two_servers(api):  # noqa: F811
    ran = []

    async def work(session, context, now):
        ran.append(now)

    async def boom(session, context, now):
        raise RuntimeError("no")

    steps = [jobs.Job("work", "day", work), jobs.Job("boom", "hour", boom), jobs.Job("weekly", "week", work, cloud_only=True)]
    now = utcnow_naive()

    async def both():
        return await asyncio.gather(jobs.run_due({}, now, steps), jobs.run_due({}, now, steps))

    first, second = api.portal.call(both)
    assert sorted(first + second) == ["work"] and len(ran) == 1
    assert sql("SELECT error FROM job_runs WHERE name = 'boom'")[0][0] == "RuntimeError"


def test_the_real_jobs_run_against_the_database(cloud, monkeypatch):
    seen = []

    async def run_gc(session):
        seen.append(True)

    ran = cloud.portal.call(jobs.run_due, {"objects_dir": server_module.storage.objects_dir, "run_gc": run_gc})
    # A job that raised is only recorded in the database (migrations silence the loggers), so name it on failure.
    assert sorted(ran) == ["billing", "cold", "gc", "purge", "report", "trials", "usage"] and seen == [True], [
        tuple(row) for row in sql("SELECT name, error FROM job_runs")]
    assert jobs.period_key("week", utcnow_naive()).count("-W") == 1


def test_pruning_old_audit_rows_keeps_the_chain_verifiable(db):  # noqa: F811
    from python.av_areas.governance.rules import verify_export
    from python.av_server.models import DBAuditLog
    from python.av_server import gc_run

    async def write(session, now):
        for i in range(6):
            session.add(DBAuditLog(action=f"step.{i}", username="t", ts=now - timedelta(days=10 - i)))
            await session.flush()

    async def prune_middle(session, now):
        return await gc_run.prune_audit(session, DBAuditLog.action.in_(["step.0", "step.2", "step.3"]))

    on_clock(db, write)
    assert on_clock(db, prune_middle) == 3
    assert db.get("/api/admin/audit/verify").json()["ok"] is True
    export = db.get("/api/admin/audit/export", params={"action_prefix": "step."}).text
    import json

    rows = [json.loads(line) for line in export.splitlines()]
    assert [r["action"] for r in rows] == ["step.1", "step.4", "step.5"]
    assert verify_export(rows, None)["ok"] is True
    rows[1]["username"] = "someone else"
    assert verify_export(rows, None)["ok"] is False


def test_a_long_audit_plan_keeps_its_history(api):  # noqa: F811
    from python.av_server.models import DBAuditLog
    from python.av_server import gc_run

    sql("INSERT INTO tenants (id, slug, name, status, settings) VALUES ('long', 'long', 'long', 'active',"
        " '{\"entitlements\": {\"plan\": \"enterprise\", \"seats\": 0, \"features\": []}}') ON CONFLICT DO NOTHING")

    async def write(session, now):
        for tenant in ("long", "00000000-0000-0000-0000-000000000001"):
            session.add(DBAuditLog(action="old", tenant_id=tenant, ts=now - timedelta(days=200)))
            await session.flush()

    async def retain(session, now):
        await gc_run.apply_retention(session, event_days=30, audit_days=90, now=now)

    on_clock(api, write)
    on_clock(api, retain)
    assert [r["tenant_id"] for r in sql("SELECT tenant_id FROM audit_log WHERE action = 'old'")] == ["long"]
    sql("DELETE FROM audit_log WHERE tenant_id = 'long'")
    sql("DELETE FROM tenants WHERE id = 'long'")


def test_device_hashes_are_stable_keyed_and_never_raw(monkeypatch):
    monkeypatch.setattr(device, "machine_id", lambda: "Machine-1")
    first = device.device_hashes()
    assert first == device.device_hashes() and len(first["machine_hash"]) == 64
    assert "machine-1" not in str(first).lower()
    monkeypatch.setattr(device, "machine_id", lambda: None)
    monkeypatch.setattr(device.uuid, "getnode", lambda: 1 << 40)
    assert device.device_hashes() == {"machine_hash": None, "mac_hash": None}

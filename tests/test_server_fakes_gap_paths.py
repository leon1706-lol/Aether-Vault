# ruff: noqa: F811
"""server.py branches reachable with scripted sessions: probes, metrics, webhook orphans, auth-spike backends, tenant suspension."""
import asyncio
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import server_module  # noqa: E402,F401


def run(coro):
    return asyncio.run(coro)


class Rows:
    def __init__(self, items=(), one=None):
        self.items, self.one = list(items), one

    def scalars(self):
        return self

    def all(self):
        return self.items

    def scalar_one_or_none(self):
        return self.one

    def scalar_one(self):
        return self.one

    def first(self):
        return self.one


class FakeDb:
    def __init__(self, *answers, fail=False):
        self.answers, self.fail, self.committed, self.info = list(answers), fail, False, {}

    async def execute(self, stmt):
        if self.fail:
            raise RuntimeError("db down")
        return self.answers.pop(0)

    async def commit(self):
        self.committed = True


class Factory:
    def __init__(self, db):
        self.db = db

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *exc):
        return False


def test_readiness_reports_a_failed_database_check():
    response = run(server_module.readiness_check(FakeDb(fail=True)))
    assert response.status_code == 503 and b'"database": false' in response.body.replace(b'":false', b'": false')


def test_metrics_survive_a_broken_queue_query_and_pool(monkeypatch):
    import python.av_server.database as database

    broken = types.SimpleNamespace()
    monkeypatch.setattr(database, "engine", broken)
    monkeypatch.setattr(database, "app_engine", types.SimpleNamespace(pool=None))
    response = run(server_module.get_metrics(FakeDb(fail=True)))
    assert response.status_code == 200
    monkeypatch.setattr(database, "app_engine", types.SimpleNamespace(pool=types.SimpleNamespace(checkedout=lambda: 1)))
    assert run(server_module.get_metrics(FakeDb(fail=True))).status_code == 200


def test_orphaned_and_deactivated_webhook_deliveries_are_dead_lettered(monkeypatch):
    orphan = types.SimpleNamespace(webhook_id="gone", status="pending", last_error=None)
    db = FakeDb(Rows([orphan]), Rows(one=None))
    monkeypatch.setattr(server_module, "system_session_factory", Factory(db))
    assert run(server_module.process_due_webhook_deliveries()) == 0
    assert orphan.status == "dead" and orphan.last_error == "webhook deleted" and db.committed


@pytest.mark.parametrize("count,expect,delete_fails", [(1, False, False), (99, True, False), (99, True, True)])
def test_redis_backed_auth_failure_counting(monkeypatch, count, expect, delete_fails):
    class Redis:
        async def eval(self, *args):
            return count

        async def delete(self, key):
            if delete_fails:
                raise RuntimeError("redis gone")

    monkeypatch.setattr(server_module, "_AUTH_SPIKE_BACKEND", "redis")
    monkeypatch.setattr(server_module.cache, "_client", Redis())
    assert run(server_module._note_auth_failure("k")) is expect


def test_redis_failure_counts_as_no_spike(monkeypatch):
    class Broken:
        async def eval(self, *args):
            raise RuntimeError("redis gone")

    monkeypatch.setattr(server_module, "_AUTH_SPIKE_BACKEND", "redis")
    monkeypatch.setattr(server_module.cache, "_client", Broken())
    assert run(server_module._note_auth_failure("k")) is False


def test_metric_jumps_ignore_non_numeric_values():
    assert server_module._detect_metric_jump({"loss": "n/a", "acc": 1.0}, {"loss": 2.0, "acc": "x"}) == []


def test_suspended_tenants_are_refused_on_every_route(monkeypatch):
    principal = types.SimpleNamespace(tenant_id="tenant-x")
    request = types.SimpleNamespace(url=types.SimpleNamespace(path="/api/runs"))
    monkeypatch.setattr(server_module, "_principal", lambda req: principal)
    monkeypatch.setitem(server_module._tenant_status_cache, "tenant-x", (time.monotonic(), "suspended"))
    with pytest.raises(server_module.HTTPException) as denied:
        run(server_module._enforce_tenant_active(request))
    assert denied.value.status_code == 403 and denied.value.detail["reason"] == "tenant_suspended"
    server_module._tenant_status_cache.pop("tenant-x")


def test_tenant_status_is_read_from_the_database_when_not_cached(monkeypatch):
    principal = types.SimpleNamespace(tenant_id="tenant-y")
    request = types.SimpleNamespace(url=types.SimpleNamespace(path="/api/runs"))
    monkeypatch.setattr(server_module, "_principal", lambda req: principal)
    monkeypatch.setattr(server_module, "async_session_factory", Factory(FakeDb(Rows(one="suspended"))))
    server_module._tenant_status_cache.pop("tenant-y", None)
    with pytest.raises(server_module.HTTPException):
        run(server_module._enforce_tenant_active(request))
    server_module._tenant_status_cache.pop("tenant-y", None)


def test_admin_user_ids_without_admin_roles_or_bindings():
    role = types.SimpleNamespace(id="r", permissions=["read"], tenant_id=None)
    assert run(server_module.access.admin_user_ids(FakeDb(Rows([role])), "t")) == set()
    admin = types.SimpleNamespace(id="r", permissions=["admin"], tenant_id=None)
    assert run(server_module.access.admin_user_ids(FakeDb(Rows([admin]), Rows([])), "t")) == set()
    assert run(server_module.access.admin_user_ids(FakeDb(Rows([admin]), Rows(["u1"]), Rows(["u1"])), "t")) == {"u1"}


def test_import_time_configuration_guards(tmp_path):
    import subprocess

    base = {"PATH": __import__("os").environ["PATH"], "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    probe = "import av_server.server as s; print(s._CORS_ORIGINS)"
    root = Path(__file__).resolve().parents[1]
    env = {**__import__("os").environ, "AV_CORS_ORIGINS": " , ", "PYTHONPATH": str(root / "python")}
    out = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, cwd=tmp_path)
    assert "'http://localhost:3000'" in out.stdout and "'http://tauri.localhost'" in out.stdout, out.stderr[-400:]
    env = {**__import__("os").environ, "AV_CAS_ISOLATION": "bogus", "PYTHONPATH": str(root / "python")}
    out = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, cwd=tmp_path)
    assert "AV_CAS_ISOLATION must be" in out.stderr and base


def ns(**kw):
    return types.SimpleNamespace(**kw)


def patch_fetch(monkeypatch, _unused, name, table):
    async def fetch(db, row_id):
        return table.get(row_id)

    monkeypatch.setattr(server_module, name, fetch)


def test_run_lineage_stops_at_cycles_and_missing_parents(monkeypatch):
    a = ns(id="a", name="a", status="ok", project_id="p", parent_run_id="b")
    b = ns(id="b", name="b", status="ok", project_id="p", parent_run_id="a")
    c = ns(id="c", name="c", status="ok", project_id="p", parent_run_id="ghost")
    patch_fetch(monkeypatch, server_module, "_fetch_run", {"a": a, "b": b, "c": c})
    cyc = run(server_module.get_run_lineage("a", depth=10, cursor=None, db=None))
    assert [n["id"] for n in cyc["lineage"]] == ["a", "b"] and cyc["next_cursor"] is None
    dangling = run(server_module.get_run_lineage("c", depth=10, cursor=None, db=None))
    assert [n["id"] for n in dangling["lineage"]] == ["c"]
    with pytest.raises(server_module.HTTPException) as bad:
        run(server_module.get_run_lineage("a", depth=10, cursor="nope", db=None))
    assert bad.value.status_code == 422


def test_improver_lineage_cursor_cycle_and_dangling_parent(monkeypatch):
    one = ns(id="i1", project_id="p", manifest_object_id="m", parent_id="i2", created_by="x", created_at=None)
    two = ns(id="i2", project_id="p", manifest_object_id="m", parent_id="i1", created_by="x", created_at=None)
    lone = ns(id="i3", project_id="p", manifest_object_id="m", parent_id="ghost", created_by="x", created_at=None)
    patch_fetch(monkeypatch, server_module, "_fetch_improver", {"i1": one, "i2": two, "i3": lone})
    assert len(run(server_module.get_improver_lineage("i1", depth=10, cursor=None, db=None))["lineage"]) == 2
    assert len(run(server_module.get_improver_lineage("i3", depth=10, cursor=None, db=None))["lineage"]) == 1
    with pytest.raises(server_module.HTTPException) as bad:
        run(server_module.get_improver_lineage("i1", depth=10, cursor="nope", db=None))
    assert "unknown improver" in bad.value.detail


def test_run_search_skips_parents_without_a_numeric_metric(monkeypatch):
    child = ns(id="c", parent_run_id="p", metrics_summary={"loss": 1.0})
    orphan = ns(id="o", parent_run_id="gone", metrics_summary={"loss": 1.0})
    blank = ns(id="b", parent_run_id="q", metrics_summary={"loss": 1.0})
    patch_fetch(monkeypatch, server_module, "_fetch_run", {"p": ns(id="p", metrics_summary={"loss": "n/a"}),
                                                           "q": ns(id="q", metrics_summary={})})
    found = run(server_module.search_runs(project_id=None, metric="loss", direction="up", min_delta=0.0, limit=5,
                                          db=FakeDb(Rows([child, orphan, blank]))))
    assert found == {"matches": []}


def test_the_last_admin_of_a_tenant_cannot_be_deleted(monkeypatch):
    async def only_admin(db, tenant_id):
        return {"u1"}

    monkeypatch.setattr(server_module.access, "admin_user_ids", only_admin)
    monkeypatch.setattr(server_module, "_effective_tenant_id", lambda request: "t")
    row = ns(id="u1", deleted_at=None)
    with pytest.raises(server_module.HTTPException) as refused:
        run(server_module.delete_user("u1", ns(), FakeDb(Rows(one=row))))
    assert refused.value.status_code == 422 and "last admin" in refused.value.detail


def test_oidc_provider_test_reports_the_issuer_metadata(monkeypatch):
    import python.av_server.sso_crypto as sso_crypto

    async def metadata(issuer):
        return {"authorization_endpoint": issuer + "/auth", "token_endpoint": issuer + "/token"}

    import python.av_server.sso_oidc as sso_oidc

    monkeypatch.setattr(sso_oidc, "_oidc_metadata", metadata)
    monkeypatch.setattr(sso_crypto, "decrypt_config", lambda cfg: {"issuer": "https://idp"})
    monkeypatch.setattr(server_module, "_effective_tenant_id", lambda request: "t")
    row = ns(kind="oidc", config={})
    result = run(server_module.test_sso_provider("p", ns(), FakeDb(Rows(one=row))))
    assert result == {"ok": True, "issuer": "https://idp", "authorization_endpoint": "https://idp/auth",
                      "token_endpoint": "https://idp/token"}


def test_audit_verification_rejects_an_unknown_starting_row():
    with pytest.raises(server_module.HTTPException) as missing:
        run(server_module.verify_audit_chain(since_id=5, limit=0, db=FakeDb(Rows(one=None))))
    assert missing.value.status_code == 404


def test_audit_chain_walk_resumes_from_a_stored_row_and_flags_bad_signatures(monkeypatch):
    from python.av_server import audit_chain

    class Stream:
        def __init__(self, rows):
            self.rows = rows

        def scalars(self):
            async def gen():
                for r in self.rows:
                    yield r
            return gen()

        async def close(self):
            return None

    row = ns(id=2, ts="t", username="u", action="a", project_id=None, status_code=200, details={}, signature="bad", chain_hash="", pruned_prev=None)
    row.chain_hash = audit_chain.compute_chain_hash("prevhash", row.ts, row.username, row.action, row.project_id, row.status_code, row.details)

    class Db(FakeDb):
        async def stream(self, stmt):
            return Stream([row])

    monkeypatch.setattr(server_module.audit_signing, "public_key_hex", lambda: "ab" * 32)
    monkeypatch.setattr(server_module.audit_signing, "verify", lambda *a: False)
    result = run(server_module.verify_audit_chain(since_id=1, limit=0, db=Db(Rows(one=("prevhash",)))))
    assert result["ok"] is True and result["signature_checks"]["failed"] == 1

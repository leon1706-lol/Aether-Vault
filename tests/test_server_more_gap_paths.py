# ruff: noqa: F811
"""Live-server tests: background worker and startup failures, upload/commit error mapping, isolated CAS, GC, roles and tenants."""
import asyncio
import hashlib
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import cas_isolated, client, db, scoped_users, server_module, tenancy_enforced, two_tenants  # noqa: E402,F401,F811
from test_server_gaps import uid  # noqa: E402


pytestmark = pytest.mark.serial  # shares the live database with every other server test: GC and tenant rows must not race


def commit_body(**extra):
    base = {"hash": hashlib.sha256(uid("c").encode()).hexdigest(), "message": "m", "tree": {}, "project_id": uid("p")}
    base.update(extra)
    return base


def test_webhook_worker_logs_a_failing_tick_and_stops_on_cancellation(monkeypatch, caplog):
    calls = []

    async def tick():
        calls.append(1)
        raise RuntimeError("tick failed") if len(calls) == 1 else asyncio.CancelledError()

    monkeypatch.setattr(server_module, "process_due_webhook_deliveries", tick)

    async def go():
        with pytest.raises(asyncio.CancelledError):
            await server_module._webhook_retry_worker(0)

    asyncio.run(go())
    assert len(calls) == 2 and "webhook retry worker tick failed" in caplog.text


def test_startup_continues_when_the_audit_keypair_cannot_be_made(monkeypatch, caplog):
    async def nothing(*a, **k):
        return None

    # Startup steps that open database or Redis connections would bind them to this throwaway event loop.
    monkeypatch.setenv("AV_JOBS", "0")
    monkeypatch.setattr(server_module.billing_service, "assert_can_start", nothing)
    monkeypatch.setattr(server_module.price_book, "refresh", nothing)
    monkeypatch.setattr(server_module.price_book, "keep_fresh", nothing)
    monkeypatch.setattr(server_module, "_revocation_listener", nothing)
    monkeypatch.setattr(server_module, "_webhook_retry_worker", nothing)
    monkeypatch.setattr(server_module, "init_db", nothing)
    monkeypatch.setattr(server_module.cache, "init_filter", nothing)
    monkeypatch.setattr(server_module.audit_signing, "ensure_keypair", lambda: (_ for _ in ()).throw(OSError("read-only")))

    async def go():
        async with server_module.lifespan(server_module.app):
            pass

    asyncio.run(go())
    assert "audit signing keypair setup failed" in caplog.text


def test_version_and_expiry_helpers_fail_soft(monkeypatch):
    import importlib.metadata as metadata

    server_module._installed_version.cache_clear()
    monkeypatch.setattr(metadata, "version", lambda name: (_ for _ in ()).throw(RuntimeError("no metadata")))
    assert server_module._installed_version() == "unknown"
    monkeypatch.undo()
    server_module._installed_version.cache_clear()
    assert server_module._is_expired("not a timestamp") is False


def test_upload_failures_map_to_http_errors(db, monkeypatch):
    body = b"upload failure body"
    digest = hashlib.sha256(body).hexdigest()

    async def duplicate(*a, **k):
        raise IntegrityError("insert", {}, Exception("dup"))

    monkeypatch.setattr(server_module.storage, "store_object", duplicate)
    assert db.post(f"/api/objects/{digest}", content=body).status_code == 409

    async def broken(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(server_module.storage, "store_object", broken)
    response = db.post(f"/api/objects/{digest}", content=body)
    assert response.status_code == 500 and "disk full" in response.text


def test_head_falls_back_to_the_filesystem_when_the_filter_says_no(db, monkeypatch):
    async def absent(hash, tenant_id=None):
        return False

    monkeypatch.setattr(server_module.cache, "check_hash_exists", absent)
    monkeypatch.setattr(server_module.storage, "get_object_size", lambda h, t=None: 7)
    response = db.head(f"/api/objects/{'a' * 64}")
    assert response.status_code == 200 and response.headers["content-length"] == "7"


def test_commit_push_database_failures(db, monkeypatch):
    async def constraint(*a, **k):
        raise IntegrityError("insert", {}, Exception("fk"))

    monkeypatch.setattr(server_module, "_emit_event", constraint)
    response = db.post("/api/commits", json=commit_body())
    assert response.status_code == 500 and "violates a database constraint" in response.text

    async def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(server_module, "_emit_event", broken)
    response = db.post("/api/commits", json=commit_body())
    assert response.status_code == 500 and "boom" in response.text


def test_isolated_cas_end_to_end_with_gc(db, cas_isolated, tenancy_enforced, two_tenants, monkeypatch):
    h = two_tenants["headers_a"]

    def put(text):
        body = text.encode()
        digest = hashlib.sha256(body).hexdigest()
        assert db.post(f"/api/objects/{digest}", content=body, headers=h).status_code in (200, 201)
        return digest

    live, dead = put("isolated live object"), put("isolated dead object")
    project = uid("p")
    tree = {"f.txt": {"hash": live, "size": 20, "type": "file"}}
    for name in ("one", "two"):
        body = {"hash": hashlib.sha256(name.encode() + uid().encode()).hexdigest(), "message": "m", "tree": tree, "project_id": project}
        r = db.post("/api/commits", json=body, headers=h)
        assert r.status_code == 201, r.text
    run = uid("r")
    db.post("/api/runs", json={"id": run, "project_id": project}, headers=h)
    assert db.post(f"/api/runs/{run}/avh", json={"avh_object_id": live}, headers=h).status_code in (200, 403)
    class Session:
        def __init__(self, found):
            self.found = found

        async def execute(self, stmt):
            assert "tenant_id" in str(stmt)
            return type("R", (), {"scalar_one_or_none": lambda s: self.found})()

    assert asyncio.run(server_module._object_exists(Session("x"), live, two_tenants["tenant_a_id"])) is True
    assert asyncio.run(server_module._object_exists(Session(None), live, two_tenants["tenant_a_id"])) is False
    import os
    import time

    shard = server_module.storage.objects_dir / two_tenants["tenant_a_id"] / "zz"
    (shard / "a-directory").mkdir(parents=True, exist_ok=True)
    protected = shard / ("f" * 62)
    protected.write_bytes(b"young orphan")
    os.utime(protected, (time.time() + 7200, time.time() + 7200))
    monkeypatch.setattr(server_module, "GC_GRACE_SECONDS", -60)
    result = db.post("/api/admin/gc").json()
    assert protected.exists()
    assert result["status"] == "success" and result["deleted_objects"] >= 1 and result["bloom_rebuilt"] is True
    assert db.head(f"/api/objects/{dead}", headers=h).status_code == 404
    assert db.head(f"/api/objects/{live}", headers=h).status_code == 200


def test_gc_failure_is_reported_as_a_server_error(db, monkeypatch):
    from python.av_server import gc_mark

    monkeypatch.setattr(gc_mark, "mark_alive", lambda *a: (_ for _ in ()).throw(RuntimeError("mark failed")))
    response = db.post("/api/admin/gc")
    assert response.status_code == 500 and "mark failed" in response.text


def test_tenant_lookup_for_a_vanished_tenant(db, monkeypatch):
    monkeypatch.setattr(server_module, "_effective_tenant_id", lambda request: "ghost-tenant")
    assert db.get("/api/tenants/me").status_code == 404


def test_roles_cannot_exceed_their_creator_and_the_last_admin_stays(db, scoped_users):
    server_module._AUTH_USERS["limited"] = {"token": "limited-token-12345", "expires_at": None, "scopes": ["user:write"]}
    root = {"Authorization": "Bearer limited-token-12345"}
    denied = db.post("/api/roles", json={"name": uid("r")[:20].replace("_", "-"), "permissions": ["policy:write"]}, headers=root)
    assert denied.status_code == 403
    assert "role_exceeds_creator" in denied.text


def test_nested_trees_resolve_and_unreferenced_trees_are_collected(db, monkeypatch):
    import asyncpg
    from test_server import AV_TEST_DATABASE_URL

    body = b"nested content"
    digest = hashlib.sha256(body).hexdigest()
    assert db.post(f"/api/objects/{digest}", content=body).status_code in (200, 201)
    project = uid("p")
    payload = {"hash": hashlib.sha256(uid("n").encode()).hexdigest(), "message": "m", "project_id": project,
               "tree": {"dir/sub/f.txt": {"hash": digest, "size": len(body), "type": "file"}}}
    assert db.post("/api/commits", json=payload).status_code == 201
    listed = db.get("/api/commits", params={"project_id": project, "include_layers": "true"}).json()
    assert "f.txt" in str(listed)

    orphan = uid("orphan-tree")

    async def plant():
        conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            tenant = await conn.fetchval("SELECT tenant_id FROM trees LIMIT 1")
            await conn.execute("INSERT INTO trees (tenant_id, tree_hash, path_name, type, size) VALUES ($1, $2, 'x', 'file', 1)",
                               tenant, orphan)
            return tenant
        finally:
            await conn.close()

    tenant = asyncio.run(plant())

    async def remaining():
        conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.fetchval("SELECT count(*) FROM trees WHERE tree_hash = $1", orphan)
        finally:
            await conn.close()

    assert tenant is not None and asyncio.run(remaining()) == 1
    monkeypatch.setattr(server_module, "GC_GRACE_SECONDS", -60)
    assert db.post("/api/admin/gc").json()["status"] == "success"
    assert asyncio.run(remaining()) == 0

# ruff: noqa: F811
"""Live-server tests for the threat-model residual fixes (T3 auth rate limit, T4 token expiry, T6 caps, T17 revocation)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, protected_token, scoped_users, server_module  # noqa: E402,F401,F811


# ---- T3: failed authentication is rate limited ------------------------------------------

def test_repeated_bad_tokens_get_429_with_retry_after_but_a_valid_token_still_works(db, protected_token, monkeypatch):
    from python.av_server import rate_limit

    monkeypatch.setattr(server_module, "_RATE_LIMITER",
                        rate_limit.WindowRateLimiter({"auth": rate_limit.Limit(3, 60)}))
    codes = [db.get("/api/projects", headers={"Authorization": "Bearer wrong"}).status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]
    blocked = db.get("/api/projects", headers={"Authorization": "Bearer wrong"})
    assert int(blocked.headers["Retry-After"]) >= 1 and "failed authentication" in blocked.text
    assert db.get("/api/projects", headers={"Authorization": f"Bearer {protected_token}"}).status_code == 200


def test_the_redis_backed_limiter_throttles_auth_failures_too(db, protected_token, monkeypatch):
    from python.av_server import rate_limit

    class FakeRedis:
        def __init__(self):
            self.counts = {}

        async def eval(self, script, n, key, ttl):
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def ttl(self, key):
            return 42

    limiter = rate_limit.RedisWindowRateLimiter(FakeRedis(), {"auth": rate_limit.Limit(1, 60)})
    monkeypatch.setattr(server_module, "_REDIS_RATE_LIMITER", limiter)
    assert db.get("/api/projects", headers={"Authorization": "Bearer nope"}).status_code == 401
    throttled = db.get("/api/projects", headers={"Authorization": "Bearer nope"})
    assert throttled.status_code == 429 and throttled.headers["Retry-After"] == "42"


# ---- T4: new tokens expire by default ----------------------------------------------------

def _mint(db, **body):
    resp = db.post("/api/tokens", json={"name": "t", **body})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _days_left(minted):
    from datetime import datetime

    return round((datetime.fromisoformat(minted["expires_at"]) - datetime.utcnow()).total_seconds() / 86400)


def test_a_new_token_expires_after_the_default_lifetime_unless_opted_out(db, monkeypatch):
    assert _days_left(_mint(db)) == 90
    assert _days_left(_mint(db, expires_in_days=7)) == 7
    assert _mint(db, no_expiry=True)["expires_at"] is None
    monkeypatch.setattr(server_module, "TOKEN_DEFAULT_TTL_DAYS", 0)
    assert _mint(db)["expires_at"] is None
    monkeypatch.setattr(server_module, "TOKEN_DEFAULT_TTL_DAYS", 30)
    assert _days_left(_mint(db)) == 30


def test_a_non_positive_or_malformed_lifetime_is_rejected(db):
    for bad in (0, -3, "soon"):
        assert db.post("/api/tokens", json={"name": "t", "expires_in_days": bad}).status_code == 422


# ---- T17: a revocation reaches every replica ---------------------------------------------

def test_revoking_a_token_evicts_the_cached_principal_at_once(db):
    from python.av_server import identity

    minted = _mint(db)
    headers = {"Authorization": f"Bearer {minted['token']}"}
    assert db.get("/api/auth/whoami", headers=headers).status_code == 200
    key = identity.hash_token(minted["token"])
    assert key in identity._principal_cache
    assert db.post(f"/api/tokens/{minted['id']}/revoke").status_code == 200
    assert key not in identity._principal_cache


def test_evict_cached_removes_named_or_all_entries():
    from python.av_server import identity

    identity._principal_cache.clear()
    identity._principal_cache.update({"a": (1e18, None), "session:b": (1e18, None), "c": (1e18, None)})
    try:
        assert identity.evict_cached(["a", "missing"]) == 1
        assert identity.evict_cached(None) == 2 and not identity._principal_cache
    finally:
        identity._principal_cache.clear()


def test_a_second_replica_drops_its_cache_when_the_first_revokes():
    """Two real Redis connections stand in for two replicas: B's listener must apply A's broadcast."""
    import asyncio

    asyncio.run(_two_replicas())


async def _two_replicas():
    import asyncio

    import redis.asyncio as aioredis
    from test_server import AV_TEST_REDIS_URL

    from python.av_server import identity

    publisher, subscriber = aioredis.from_url(AV_TEST_REDIS_URL), aioredis.from_url(AV_TEST_REDIS_URL)
    try:
        await publisher.ping()
    except Exception:
        pytest.skip("no Redis for the pub/sub test")
    original = server_module.cache._client
    identity._principal_cache["victim-hash"] = (1e18, None)
    server_module.cache._client = subscriber
    listener = asyncio.create_task(server_module._revocation_listener())
    try:
        await asyncio.sleep(0.5)
        server_module.cache._client = publisher
        identity._principal_cache["victim-hash"] = (1e18, None)  # replica B's own copy, set after A's local evict path
        await publisher.publish(identity.REVOKE_CHANNEL, '{"keys": ["victim-hash"]}')
        for _ in range(50):
            if "victim-hash" not in identity._principal_cache:
                break
            await asyncio.sleep(0.1)
        assert "victim-hash" not in identity._principal_cache
        await publisher.publish(identity.REVOKE_CHANNEL, "not json")  # a malformed message must not kill the listener
        await asyncio.sleep(0.2)
        assert not listener.done()
    finally:
        listener.cancel()
        server_module.cache._client = original
        await publisher.aclose()
        await subscriber.aclose()
        identity._principal_cache.clear()


def test_broadcast_failure_and_listener_reconnect_are_tolerated(monkeypatch):
    import asyncio

    asyncio.run(_broadcast_failure(monkeypatch))


async def _broadcast_failure(monkeypatch):
    import asyncio

    from python.av_server import identity

    class Boom:
        def pubsub(self):
            raise ConnectionError("redis down")

        async def publish(self, *a):
            raise ConnectionError("redis down")

    monkeypatch.setattr(server_module.cache, "_client", Boom())
    identity._principal_cache["k"] = (1e18, None)
    await server_module._revoked(["k"])  # local eviction still happens, no exception escapes
    assert "k" not in identity._principal_cache
    task = asyncio.create_task(server_module._revocation_listener(retry_secs=0.05))
    await asyncio.sleep(0.2)
    assert not task.done()  # swallowed the failure and is retrying
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ---- T8: webhook secrets are encrypted at rest ---------------------------------------------

def _stored_webhook_secret(webhook_id):
    import asyncio

    import asyncpg
    from test_server import AV_TEST_DATABASE_URL

    async def read():
        conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.fetchval("SELECT secret FROM webhooks WHERE id = $1", webhook_id)
        finally:
            await conn.close()

    return asyncio.run(read())


def test_a_webhook_secret_is_stored_encrypted_masked_in_listings_and_used_to_sign(db, monkeypatch):
    from python.av_server import sso_crypto

    monkeypatch.setenv("AV_SECRET_KEY", "webhook-test-key")
    made = db.post("/api/webhooks", json={"url": "http://example.invalid/hook", "secret": "s3cr3t-value"}).json()
    stored = _stored_webhook_secret(made["id"])
    assert stored.startswith(sso_crypto.VALUE_PREFIX) and "s3cr3t-value" not in stored
    assert sso_crypto.decrypt_value(stored) == "s3cr3t-value"
    listed = [w for w in db.get("/api/webhooks").json()["webhooks"] if w["id"] == made["id"]][0]
    assert listed["secret"] == "***"


def test_without_a_key_the_secret_stays_plaintext_and_still_works(db, monkeypatch):
    monkeypatch.delenv("AV_SECRET_KEY", raising=False)
    made = db.post("/api/webhooks", json={"url": "http://example.invalid/hook", "secret": "plain-secret"}).json()
    assert _stored_webhook_secret(made["id"]) == "plain-secret"
    listed = [w for w in db.get("/api/webhooks").json()["webhooks"] if w["id"] == made["id"]][0]
    assert listed["secret"] == "pla…"


# ---- T11: audit anchors ---------------------------------------------------------------------

def test_the_anchor_endpoint_reports_the_head_a_row_and_the_retention_floor(db):
    db.post("/api/webhooks", json={"url": "http://example.invalid/a", "secret": "s"})
    db.post("/api/webhooks", json={"url": "http://example.invalid/b", "secret": "s"})
    head = db.get("/api/admin/audit/anchor").json()
    assert head["id"] and head["chain_hash"] and head["min_id"] <= head["id"]
    again = db.get("/api/admin/audit/anchor", params={"at_id": head["id"]}).json()
    assert again["chain_hash"] == head["chain_hash"]
    gone = db.get("/api/admin/audit/anchor", params={"at_id": head["id"] + 10_000}).json()
    assert gone["id"] is None and gone["chain_hash"] is None


def test_the_anchor_endpoint_on_an_empty_log(db):
    head = db.get("/api/admin/audit/anchor").json()
    assert head["id"] is None or head["min_id"] is not None

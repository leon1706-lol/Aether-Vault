# ruff: noqa: F811
"""AV-04: tenancy enforcement refuses shared object storage and a role that bypasses row-level security."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import AV_TEST_APP_DATABASE_URL, AV_TEST_DATABASE_URL, client, db, server_module  # noqa: E402,F401,F811

from python.av_server import database, edition  # noqa: E402

ENFORCED = {"AV_TENANCY_ENFORCE": "1", "AV_APP_DATABASE_URL": "postgresql+asyncpg://av_app:x@h/d"}


def test_tenancy_off_has_no_requirements():
    assert edition.tenancy_problems({}) == []
    edition.check_startup({})


def test_enforcement_with_shared_storage_refuses_to_start():
    with pytest.raises(RuntimeError, match="read another's objects"):
        edition.check_startup(ENFORCED)
    with pytest.raises(RuntimeError, match="AV_CAS_ISOLATION=shared"):
        edition.check_startup({**ENFORCED, "AV_CAS_ISOLATION": "shared"})


def test_isolated_storage_or_an_explicit_acknowledgement_is_accepted():
    edition.check_startup({**ENFORCED, "AV_CAS_ISOLATION": "isolated"})
    edition.check_startup({**ENFORCED, "AV_CAS_SHARED_ACK": "1"})
    assert edition.tenancy_problems({**ENFORCED, "AV_CAS_SHARED_ACK": "0"})


def test_enforcement_without_an_app_role_refuses_to_start():
    env = {"AV_TENANCY_ENFORCE": "1", "AV_CAS_ISOLATION": "isolated"}
    with pytest.raises(RuntimeError, match="AV_APP_DATABASE_URL"):
        edition.check_startup(env)


def test_both_problems_are_reported_together():
    with pytest.raises(RuntimeError) as exc:
        edition.check_startup({"AV_TENANCY_ENFORCE": "1"})
    assert "shared" in str(exc.value) and "AV_APP_DATABASE_URL" in str(exc.value)


def _problem_for(monkeypatch, url, enforce=True):
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(url)
    monkeypatch.setattr(database, "app_engine", engine)
    monkeypatch.setattr(database, "TENANCY_ENFORCE", enforce)
    try:
        return asyncio.run(database.app_role_problem())
    finally:
        asyncio.run(engine.dispose())


def test_superuser_role_is_detected_against_real_postgres(db, monkeypatch):
    """`av_user` (the owner/migration role) must be refused as the request-serving role; `av_app` must pass."""
    assert "BYPASSRLS" in _problem_for(monkeypatch, AV_TEST_DATABASE_URL)
    assert _problem_for(monkeypatch, AV_TEST_APP_DATABASE_URL) is None


def test_role_check_is_skipped_when_enforcement_is_off(monkeypatch):
    assert _problem_for(monkeypatch, AV_TEST_DATABASE_URL, enforce=False) is None


def test_role_check_is_skipped_off_postgres(monkeypatch):
    monkeypatch.setattr(database, "TENANCY_ENFORCE", True)

    class Dialect:
        name = "sqlite"

    class FakeEngine:
        dialect = Dialect()

    monkeypatch.setattr(database, "app_engine", FakeEngine())
    assert asyncio.run(database.app_role_problem()) is None


def test_missing_role_row_is_reported(monkeypatch):
    monkeypatch.setattr(database, "TENANCY_ENFORCE", True)

    class Result:
        def first(self):
            return None

    class Conn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, *a):
            return Result()

    class Dialect:
        name = "postgresql"

    class FakeEngine:
        dialect = Dialect()

        def connect(self):
            return Conn()

    monkeypatch.setattr(database, "app_engine", FakeEngine())
    assert "does not exist" in asyncio.run(database.app_role_problem())


# ---- AV-17: browser handoff -------------------------------------------------------------------------------------------

import contextlib  # noqa: E402


@contextlib.contextmanager
def protected(server_module_, token="owner-token-av17"):
    server_module_.AV_API_TOKEN = token
    try:
        yield token
    finally:
        server_module_.AV_API_TOKEN = ""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_handoff_requires_a_credential(db):
    with protected(server_module):
        assert db.post("/api/auth/handoff").status_code == 401
        assert db.post("/api/auth/handoff", headers=_auth("wrong")).status_code == 401


def test_code_is_single_use_and_never_the_token(db):
    with protected(server_module) as token:
        issued = db.post("/api/auth/handoff", headers=_auth(token)).json()
        assert issued["expires_in"] == 60 and token not in issued["code"]
        first = db.post("/api/auth/handoff/redeem", json={"code": issued["code"]})
        assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
        body = first.json()
        assert body["access_token"].startswith("avh_") and token not in first.text
        assert db.post("/api/auth/handoff/redeem", json={"code": issued["code"]}).status_code == 401


def test_redeemed_session_authenticates_but_is_not_the_long_lived_token(db):
    with protected(server_module) as token:
        code = db.post("/api/auth/handoff", headers=_auth(token)).json()["code"]
        access = db.post("/api/auth/handoff/redeem", json={"code": code}).json()["access_token"]
        assert db.get("/api/commits", headers=_auth(access)).status_code == 200
        assert db.get("/api/commits").status_code == 401
        assert access != token


def test_refresh_cookie_is_httponly_scoped_and_rotates(db):
    with protected(server_module) as token:
        code = db.post("/api/auth/handoff", headers=_auth(token)).json()["code"]
        res = db.post("/api/auth/handoff/redeem", json={"code": code})
        cookie = res.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api/auth/handoff/refresh" in cookie
        refresh = res.cookies.get("av_handoff") or cookie.split("av_handoff=")[1].split(";")[0]
        again = db.post("/api/auth/handoff/refresh", cookies={"av_handoff": refresh})
        assert again.status_code == 200 and again.json()["access_token"] != res.json()["access_token"]
        assert db.post("/api/auth/handoff/refresh", cookies={"av_handoff": refresh}).status_code == 401  # rotated away
        assert db.post("/api/auth/handoff/refresh").status_code == 401


@pytest.mark.parametrize("code", ["", "x" * 500, None, "nope", 5])
def test_bad_codes_are_refused(db, code):
    assert db.post("/api/auth/handoff/redeem", json={"code": code}).status_code == 401


def test_expired_code_is_refused(db):
    with protected(server_module) as token:
        code = db.post("/api/auth/handoff", headers=_auth(token)).json()["code"]
        asyncio.run(_expire(code))
        assert db.post("/api/auth/handoff/redeem", json={"code": code}).status_code == 401


async def _expire(code):
    import redis.asyncio as aioredis

    from python.av_server import handoff

    r = aioredis.from_url(__import__("os").environ["REDIS_URL"], decode_responses=True)
    try:
        await r.delete(handoff._key("code", code))
    finally:
        await r.aclose()


def test_only_handoff_prefixed_tokens_touch_redis_and_unknown_ones_fail():
    from python.av_server import handoff

    class Boom:
        async def get(self, key):
            raise AssertionError("must not be called")

    assert asyncio.run(handoff.resolve_access(Boom(), "plain-token")) is None


def test_sso_session_code_returns_the_session_token_once_without_a_cookie(db):
    import redis.asyncio as aioredis

    from python.av_server import handoff

    async def issue():
        r = aioredis.from_url(__import__("os").environ["REDIS_URL"], decode_responses=True)
        try:
            return await handoff.issue_for_session(r, "sso-session-token")
        finally:
            await r.aclose()

    code = asyncio.run(issue())
    res = db.post("/api/auth/handoff/redeem", json={"code": code})
    assert res.status_code == 200 and res.json()["access_token"] == "sso-session-token"
    assert "set-cookie" not in res.headers and res.headers["cache-control"] == "no-store"
    assert db.post("/api/auth/handoff/redeem", json={"code": code}).status_code == 401


def test_the_handoff_route_refuses_an_unresolved_or_anonymous_caller():
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from python.av_server import handoff

    for principal in (None, SimpleNamespace(auth_method="anonymous")):
        app = FastAPI()
        app.include_router(handoff.routes(lambda: object(), lambda request, p=principal: p))
        resp = TestClient(app).post("/api/auth/handoff")
        assert resp.status_code == 401 and resp.json()["detail"]["error"] == "sign_in_required"


class _MemRedis:
    def __init__(self):
        self.data, self.ttl = {}, {}

    async def set(self, key, value, ex=None):
        self.data[key], self.ttl[key] = value, ex

    async def get(self, key):
        return self.data.get(key)

    async def execute_command(self, name, key):
        return self.data.pop(key, None)


def _principal():
    from types import SimpleNamespace

    return SimpleNamespace(username="u", tenant_id="t", scopes=["read"], granted=[])


def test_a_revoked_source_credential_ends_the_handoff_session():
    from python.av_server import handoff

    redis, state = _MemRedis(), {"alive": True}

    async def alive(src):
        assert src == "src-hash"
        return state["alive"]

    async def run():
        code = await handoff.issue_code(redis, _principal(), "src-hash")
        res = await handoff.redeem(redis, code, alive)
        access = __import__("json").loads(res.body)["access_token"]
        refresh_cookie = res.headers["set-cookie"].split("av_handoff=")[1].split(";")[0]
        assert await handoff.resolve_access(redis, access, alive) is not None
        state["alive"] = False
        assert await handoff.resolve_access(redis, access, alive) is None
        with pytest.raises(Exception) as caught:
            await handoff.refresh(redis, refresh_cookie, alive)
        assert caught.value.status_code == 401
        code2 = await handoff.issue_code(redis, _principal(), "src-hash")
        with pytest.raises(Exception) as caught:
            await handoff.redeem(redis, code2, alive)
        assert caught.value.status_code == 401

    asyncio.run(run())


def test_refreshing_never_extends_the_absolute_chain_lifetime():
    import json
    import time

    from python.av_server import handoff

    redis = _MemRedis()

    async def run():
        code = await handoff.issue_code(redis, _principal())
        res = await handoff.redeem(redis, code)
        cookie = res.headers["set-cookie"].split("av_handoff=")[1].split(";")[0]
        first_until = json.loads(redis.data[handoff._key("ref", cookie)])["until"]
        again = await handoff.refresh(redis, cookie)
        cookie2 = again.headers["set-cookie"].split("av_handoff=")[1].split(";")[0]
        assert json.loads(redis.data[handoff._key("ref", cookie2)])["until"] == first_until
        redis.data[handoff._key("ref", cookie2)] = json.dumps({**json.loads(redis.data[handoff._key("ref", cookie2)]),
                                                              "until": time.time() - 1})
        with pytest.raises(Exception) as caught:
            await handoff.refresh(redis, cookie2)
        assert caught.value.status_code == 401

    asyncio.run(run())


def test_source_liveness_covers_revoked_expired_valid_and_unknown_credentials(monkeypatch):
    import datetime
    from types import SimpleNamespace

    from python.av_server import server

    rows = []

    class _Result:
        def __init__(self, row):
            self.row = row

        def scalar_one_or_none(self):
            return self.row

    class _Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, _query):
            return _Result(rows.pop(0) if rows else None)

    monkeypatch.setattr(server, "async_session_factory", lambda: _Db())
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    hour = datetime.timedelta(hours=1)
    cases = [
        ([None, None], True),  # a shared-secret environment token has no row and cannot be revoked here
        ([SimpleNamespace(revoked_at=now, expires_at=None)], False),
        ([SimpleNamespace(revoked_at=None, expires_at=now - hour)], False),
        ([SimpleNamespace(revoked_at=None, expires_at=now + hour)], True),
        ([None, SimpleNamespace(revoked_at=None, expires_at=None)], True),
    ]
    for queued, expected in cases:
        rows[:] = queued
        assert asyncio.run(server._handoff_source_alive("h")) is expected

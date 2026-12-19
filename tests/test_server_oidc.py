# ruff: noqa: F811
"""OIDC login, callback and the device-code flow against the live test server, with the IdP faked."""
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

pytest.importorskip("cryptography")
from python.av_server import sso_oidc  # noqa: E402

ADMIN = {"Authorization": "Bearer trainer-token-12345"}
METADATA = {"authorization_endpoint": "https://idp.example/auth", "token_endpoint": "https://idp.example/token",
            "jwks_uri": "https://idp.example/jwks"}


@pytest.fixture
def provider(db, scoped_users, monkeypatch):
    monkeypatch.setenv("AV_SECRET_KEY", "test-secret-key-for-oidc")
    monkeypatch.setenv("AV_PUBLIC_URL", "http://av.test")
    monkeypatch.setenv("AV_WEBUI_URL", "http://web.test")
    made = db.post("/api/sso-providers", headers=ADMIN, json={
        "kind": "oidc", "name": "idp", "config": {"issuer": "https://idp.example", "client_id": "cid", "client_secret": "sec",
                                                  "jit_provisioning": True}})
    assert made.status_code == 200, made.text

    async def metadata(issuer):
        return METADATA

    monkeypatch.setattr(sso_oidc, "_oidc_metadata", metadata)
    return made.json()["id"]


def test_login_redirects_to_the_idp_with_pkce(db, provider):
    resp = db.get(f"/api/auth/oidc/{provider}/login", params={"device_user_code": "ABCD"}, follow_redirects=False)
    assert resp.status_code in (302, 307)
    location = resp.headers["location"]
    assert location.startswith("https://idp.example/auth?") and "code_challenge_method=S256" in location and "client_id=cid" in location
    assert f"av_oidc_state_{provider}=" in resp.headers["set-cookie"]
    assert db.get("/api/auth/oidc/missing/login", follow_redirects=False).status_code == 404


def test_device_verify_refuses_a_pending_record_with_a_malformed_provider_id(db, monkeypatch):
    from python.av_server import device_flow

    async def pending(user_code):
        return {"provider_id": "bad/provider"}

    monkeypatch.setattr(device_flow, "lookup_by_user_code", pending)
    assert db.get("/api/auth/device/verify", params={"user_code": "ABCD-1234"}, follow_redirects=False).status_code == 404


def test_device_verify_redirects_with_the_stored_user_code_not_the_query(db, monkeypatch):
    from python.av_server import device_flow

    async def pending(user_code):
        return {"provider_id": "p1", "user_code": "ABCD-1234"}

    monkeypatch.setattr(device_flow, "lookup_by_user_code", pending)
    resp = db.get("/api/auth/device/verify", params={"user_code": "whatever"}, follow_redirects=False)
    assert resp.headers["location"] == "/api/auth/oidc/p1/login?device_user_code=ABCD-1234"

    async def legacy(user_code):
        return {"provider_id": "p1"}

    monkeypatch.setattr(device_flow, "lookup_by_user_code", legacy)
    assert db.get("/api/auth/device/verify", params={"user_code": "x"}, follow_redirects=False).status_code == 404


def test_login_refuses_a_malformed_device_user_code(db, provider):
    resp = db.get(f"/api/auth/oidc/{provider}/login", params={"device_user_code": "a;b=c\r\nSet-Cookie: x"}, follow_redirects=False)
    assert resp.status_code == 400 and "set-cookie" not in resp.headers


def _login_state(db, provider):
    db.cookies.clear()
    resp = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    assert resp.status_code in (302, 307)
    state = parse_qs(urlsplit(resp.headers["location"]).query)["state"][0]
    assert db.cookies.get(f"av_oidc_state_{provider}").strip('"') == sso_oidc._state_binding(state)
    return state


class FakeHttp:
    def __init__(self, status=200, body=None):
        self.status, self.body = status, body if body is not None else {"id_token": "jwt"}

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, data=None):
        class R:
            status_code = self.status
            text = "denied"

            def json(s):
                return self.body

        return R()


def claims(nonce_ok=True, sub="oidc-sub-1"):
    async def verify(id_token, config, metadata, expected_nonce):
        return {"sub": sub, "email": "oidc@example.com", "name": "O", "groups": ["g"]}

    return verify


def test_callback_rejects_state_problems(db, provider):
    assert db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": "s"}).status_code == 400
    db.cookies.set(f"av_oidc_state_{provider}", sso_oidc._state_binding("tampered.sig"))
    assert "Invalid or expired" in db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": "tampered.sig"}).text
    expired = sso_oidc._sign_state({"exp": time.time() - 5})
    db.cookies.set(f"av_oidc_state_{provider}", sso_oidc._state_binding(expired))
    assert "expired" in db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": expired}).text
    db.cookies.clear()


def test_callback_exchange_failures(db, provider, monkeypatch):
    state = _login_state(db, provider)
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", FakeHttp(status=400))
    assert "token exchange failed" in db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state}).text
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", FakeHttp(body={}))
    assert "no id_token" in db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state}).text
    db.cookies.clear()


def test_callback_logs_in_and_redirects_to_the_webui(db, provider, monkeypatch):
    state = _login_state(db, provider)
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", FakeHttp())
    monkeypatch.setattr(sso_oidc, "_verify_id_token", claims())
    resp = db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert resp.status_code in (302, 307) and resp.headers["location"].startswith("http://web.test/#handoff=")
    db.cookies.clear()


def test_callback_refuses_when_provisioning_fails(db, provider, monkeypatch):
    async def refuse(*a, **k):
        raise sso_oidc.SsoProvisioningError("jit_disabled", "no account")

    state = _login_state(db, provider)
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", FakeHttp())
    monkeypatch.setattr(sso_oidc, "_verify_id_token", claims())
    monkeypatch.setattr(sso_oidc, "upsert_user_from_claims", refuse)
    resp = db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state})
    assert resp.status_code == 403 and "no account" in resp.text, resp.text
    db.cookies.clear()


def test_device_flow_end_to_end(db, provider, monkeypatch):
    assert db.post("/api/auth/device/code", json={}).status_code == 422
    assert db.post("/api/auth/device/code", json={"provider_id": "nope"}).status_code == 404
    started = db.post("/api/auth/device/code", json={"provider_id": provider}).json()
    assert started["verification_uri"].startswith("http://av.test/api/auth/device/verify?user_code=")
    assert db.post("/api/auth/device/token", json={}).status_code == 422
    pending = db.post("/api/auth/device/token", json={"device_code": started["device_code"]})
    assert pending.status_code == 400 and "authorization_pending" in pending.text
    assert db.get("/api/auth/device/verify", params={"user_code": "NOPE-0000"}, follow_redirects=False).status_code == 404
    verify = db.get("/api/auth/device/verify", params={"user_code": started["user_code"]}, follow_redirects=False)
    assert verify.status_code in (302, 307) and f"/api/auth/oidc/{provider}/login?device_user_code=" in verify.headers["location"]

    db.cookies.clear()
    started_login = db.get(verify.headers["location"], follow_redirects=False)
    state = parse_qs(urlsplit(started_login.headers["location"]).query)["state"][0]
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", FakeHttp())
    monkeypatch.setattr(sso_oidc, "_verify_id_token", claims(sub="oidc-dev"))
    done = db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert done.headers["location"] == "http://web.test/device-approved"
    token = db.post("/api/auth/device/token", json={"device_code": started["device_code"]}).json()
    assert token["token_type"] == "bearer" and token["access_token"]
    db.cookies.clear()
    gone = db.post("/api/auth/device/token", json={"device_code": "unknown-code"})
    assert gone.status_code == 400 and "expired_token" in gone.text


def test_secret_key_is_required_to_sign_state(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.delenv("AV_SECRET_KEY", raising=False)
    with pytest.raises(HTTPException) as err:
        sso_oidc._sign_state({"a": 1})
    assert err.value.status_code == 500


def test_metadata_and_jwks_are_cached(monkeypatch):
    import asyncio

    calls = []

    class Http:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            calls.append(url)

            class R:
                def raise_for_status(s):
                    pass

                def json(s):
                    return {"url": url}

            return R()

    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", Http)
    sso_oidc._metadata_cache.clear()
    sso_oidc._jwks_cache.clear()
    real = sso_oidc.__dict__["_oidc_metadata"]
    assert asyncio.run(real("https://i.example/")) == {"url": "https://i.example/.well-known/openid-configuration"}
    assert asyncio.run(real("https://i.example/"))["url"].endswith("openid-configuration") and len(calls) == 1
    assert asyncio.run(sso_oidc._jwks("https://i.example/jwks")) == {"url": "https://i.example/jwks"}
    asyncio.run(sso_oidc._jwks("https://i.example/jwks"))
    assert len(calls) == 2


def test_verify_id_token_checks_the_nonce(monkeypatch):
    import asyncio
    import types

    import jwt as pyjwt

    class Key:
        key = "k"

    class Client:
        def __init__(self, uri):
            pass

        def get_signing_key_from_jwt(self, token):
            return Key()

    monkeypatch.setattr("jwt.PyJWKClient", Client)
    monkeypatch.setattr(pyjwt, "decode", lambda *a, **k: {"sub": "s", "nonce": "n1"})
    cfg = {"client_id": "c", "issuer": "https://i"}
    assert asyncio.run(sso_oidc._verify_id_token("t", cfg, {"jwks_uri": "u"}, "n1"))["sub"] == "s"
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="nonce"):
        asyncio.run(sso_oidc._verify_id_token("t", cfg, {"jwks_uri": "u"}, "other"))
    assert types


class _FailingHttp(FakeHttp):
    async def post(self, url, data=None):
        import httpx

        raise httpx.ConnectError("idp down")


def test_callback_answers_502_when_the_idp_is_unreachable(db, provider, monkeypatch):
    state = _login_state(db, provider)
    monkeypatch.setattr(sso_oidc.httpx, "AsyncClient", _FailingHttp())
    resp = db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "c", "state": state})
    assert resp.status_code == 502 and "could not be reached" in resp.text
    db.cookies.clear()


@pytest.mark.parametrize("error", ["issuer", "key", "value", "http"])
def test_verify_id_token_turns_any_verification_failure_into_401(monkeypatch, error):
    import asyncio

    import httpx
    import jwt as pyjwt
    from fastapi import HTTPException

    class Key:
        key = "k"

    class Client:
        def __init__(self, uri):
            pass

        def get_signing_key_from_jwt(self, token):
            return Key()

    raised = {"issuer": pyjwt.InvalidIssuerError("iss"), "key": KeyError("kid"), "value": ValueError("bad"),
              "http": httpx.ConnectError("jwks down")}[error]

    def decode(*a, **k):
        raise raised

    monkeypatch.setattr("jwt.PyJWKClient", Client)
    monkeypatch.setattr(pyjwt, "decode", decode)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(sso_oidc._verify_id_token("t", {"client_id": "c", "issuer": "https://i"}, {"jwks_uri": "u"}, "n"))
    assert caught.value.status_code == 401


def test_verify_id_token_lets_an_http_error_from_the_guarded_key_fetch_through(monkeypatch):
    import asyncio

    from fastapi import HTTPException

    async def jwks(uri):
        raise HTTPException(status_code=502, detail="blocked")

    monkeypatch.setattr(sso_oidc.edition, "block_private_urls", lambda: True)
    monkeypatch.setattr(sso_oidc, "_jwks", jwks)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(sso_oidc._verify_id_token("t", {"client_id": "c", "issuer": "https://i"}, {"jwks_uri": "u"}, "n"))
    assert caught.value.status_code == 502

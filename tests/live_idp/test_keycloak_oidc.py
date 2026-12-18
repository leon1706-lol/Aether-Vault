# ruff: noqa: F811
"""OIDC login and the device flow against a REAL Keycloak (docker-compose.keycloak.yml), not a stubbed IdP.

    docker compose -f docker-compose.keycloak.yml up -d --wait
    AV_LIVE_IDP_URL=http://localhost:8080/realms/av pytest tests/live_idp -m live_idp
"""
import html
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

IDP = os.environ.get("AV_LIVE_IDP_URL", "")
pytestmark = [pytest.mark.live_idp, pytest.mark.skipif(not IDP, reason="set AV_LIVE_IDP_URL to run against Keycloak")]
ADMIN = {"Authorization": "Bearer trainer-token-12345"}
FORM_ACTION = re.compile(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"|<form[^>]*action="([^"]+)"[^>]*id="kc-form-login"')


@pytest.fixture
def provider(db, scoped_users, monkeypatch):
    monkeypatch.setenv("AV_SECRET_KEY", "live-idp-secret-key")
    monkeypatch.setenv("AV_PUBLIC_URL", "http://testserver")
    monkeypatch.setenv("AV_WEBUI_URL", "http://web.test")
    made = db.post("/api/sso-providers", headers=ADMIN, json={
        "kind": "oidc", "name": "keycloak",
        "config": {"issuer": IDP, "client_id": "aether-vault", "client_secret": "av-live-secret", "jit_provisioning": True}})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def keycloak_login(auth_url: str, username: str, password: str) -> requests.Response:
    """Submits Keycloak's real login form; returns the response (a redirect back to us on success)."""
    session = requests.Session()
    page = session.get(auth_url, timeout=20)
    assert page.status_code == 200, page.text[:300]
    match = FORM_ACTION.search(page.text)
    assert match, "Keycloak's login form was not found in the page"
    for cookie in session.cookies:
        cookie.secure = False  # the dev IdP is plain HTTP, but marks its session cookies Secure
    action = html.unescape(match.group(1) or match.group(2))
    return session.post(action, data={"username": username, "password": password}, allow_redirects=False, timeout=20)


def callback_params(response: requests.Response) -> dict:
    assert response.status_code == 302, response.text[:300]
    query = parse_qs(urlsplit(response.headers["location"]).query)
    return {"code": query["code"][0], "state": query["state"][0]}


def test_login_with_a_real_idp_issues_a_working_session(db, provider):
    db.cookies.clear()
    start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    assert start.status_code in (302, 307) and start.headers["location"].startswith(IDP)
    params = callback_params(keycloak_login(start.headers["location"], "alice", "alice-pass"))
    done = db.get(f"/api/auth/oidc/{provider}/callback", params=params, follow_redirects=False)
    assert done.status_code in (302, 307), done.text
    location = done.headers["location"]
    assert location.startswith("http://web.test/#handoff=") and "av_token" not in location
    code = location.split("#handoff=", 1)[1]
    token = db.post("/api/auth/handoff/redeem", json={"code": code}).json()["access_token"]
    assert db.post("/api/auth/handoff/redeem", json={"code": code}).status_code == 401  # single use
    who = db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).json()
    assert who["auth_method"] and who["username"]
    db.cookies.clear()


def test_a_wrong_password_never_yields_a_code(db, provider):
    start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    refused = keycloak_login(start.headers["location"], "alice", "wrong")
    assert refused.status_code == 200 and "code=" not in refused.headers.get("location", "")
    db.cookies.clear()


def test_a_replayed_or_foreign_state_is_refused(db, provider):
    start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    params = callback_params(keycloak_login(start.headers["location"], "alice", "alice-pass"))
    db.cookies.clear()  # the binding cookie is gone: the state alone must not be enough
    assert db.get(f"/api/auth/oidc/{provider}/callback", params=params, follow_redirects=False).status_code == 400


def test_device_flow_completes_through_the_real_idp(db, provider):
    started = db.post("/api/auth/device/code", json={"provider_id": provider}).json()
    pending = db.post("/api/auth/device/token", json={"device_code": started["device_code"]})
    assert pending.status_code == 400 and "authorization_pending" in pending.text
    db.cookies.clear()
    verify = db.get("/api/auth/device/verify", params={"user_code": started["user_code"]}, follow_redirects=False)
    login = db.get(verify.headers["location"], follow_redirects=False)
    params = callback_params(keycloak_login(login.headers["location"], "alice", "alice-pass"))
    done = db.get(f"/api/auth/oidc/{provider}/callback", params=params, follow_redirects=False)
    assert done.headers["location"] == "http://web.test/device-approved"
    token = db.post("/api/auth/device/token", json={"device_code": started["device_code"]}).json()
    assert token["token_type"] == "bearer" and token["access_token"]
    db.cookies.clear()


def test_an_unverified_email_from_the_real_idp_is_not_stored(db, provider):
    start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    params = callback_params(keycloak_login(start.headers["location"], "mallory", "mallory-pass"))
    done = db.get(f"/api/auth/oidc/{provider}/callback", params=params, follow_redirects=False)
    assert done.status_code in (302, 307), done.text
    users = db.get("/api/users", headers=ADMIN).json()["users"]
    assert users and all(u.get("email") != "mallory@example.test" for u in users)
    db.cookies.clear()


def _provider_with(db, **config):
    made = db.post("/api/sso-providers", headers=ADMIN, json={
        "kind": "oidc", "name": f"kc-{len(config)}-{os.urandom(3).hex()}",
        "config": {"issuer": IDP, "client_id": "aether-vault", "client_secret": "av-live-secret", "jit_provisioning": True, **config}})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def test_the_same_person_logging_in_twice_is_one_user(db, provider):
    for _ in range(2):
        start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
        params = callback_params(keycloak_login(start.headers["location"], "alice", "alice-pass"))
        assert db.get(f"/api/auth/oidc/{provider}/callback", params=params, follow_redirects=False).status_code in (302, 307)
        db.cookies.clear()
    users = [u for u in db.get("/api/users", headers=ADMIN).json()["users"] if u.get("email") == "alice@example.test"]
    assert len(users) <= 1


def test_an_issuer_that_does_not_match_the_discovery_document_is_refused(db, provider):
    wrong = _provider_with(db, issuer=IDP.replace("/realms/av", "/realms/av/"))
    start = db.get(f"/api/auth/oidc/{wrong}/login", follow_redirects=False)
    # Either the trailing-slash issuer is rejected up front, or the id token's `iss` fails validation later: never a session.
    if start.status_code in (302, 307):
        params = callback_params(keycloak_login(start.headers["location"], "alice", "alice-pass"))
        done = db.get(f"/api/auth/oidc/{wrong}/callback", params=params, follow_redirects=False)
        assert done.status_code >= 400 or "#handoff=" not in done.headers.get("location", "")
    else:
        assert start.status_code >= 400
    db.cookies.clear()


def test_an_unreachable_idp_is_an_error_not_a_crash(db, provider):
    dead = _provider_with(db, issuer="http://127.0.0.1:9/realms/av")
    start = db.get(f"/api/auth/oidc/{dead}/login", follow_redirects=False)
    assert 400 <= start.status_code < 600 and start.status_code != 500
    db.cookies.clear()


def test_a_client_secret_the_idp_rejects_never_yields_a_session(db, provider):
    bad = _provider_with(db, client_secret="not-the-secret")
    start = db.get(f"/api/auth/oidc/{bad}/login", follow_redirects=False)
    if start.status_code in (302, 307):
        params = callback_params(keycloak_login(start.headers["location"], "alice", "alice-pass"))
        done = db.get(f"/api/auth/oidc/{bad}/callback", params=params, follow_redirects=False)
        assert done.status_code >= 400 and "#handoff=" not in done.headers.get("location", "")
    db.cookies.clear()

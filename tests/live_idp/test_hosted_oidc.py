# ruff: noqa: F811
"""OIDC login against a hosted tenant (Okta or Microsoft Entra ID), driven by environment so a real tenant is optional.

Each provider needs: AV_<P>_ISSUER, AV_<P>_CLIENT_ID, AV_<P>_CLIENT_SECRET, AV_<P>_USER, AV_<P>_PASSWORD (P = OKTA or ENTRA).
The hosted login page is browser-driven, so what runs here without a browser is everything the registry controls:
discovery, the authorization redirect (PKCE, state, nonce, scopes), and refusal of a callback it did not start. The
interactive login itself runs in `tests/live_idp/browser/` when AV_<P>_BROWSER=1 and Playwright is installed.
"""
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

ADMIN = {"Authorization": "Bearer trainer-token-12345"}
PROVIDERS = {"okta": "OKTA", "entra": "ENTRA"}


def settings(prefix: str) -> dict | None:
    env = {k: os.environ.get(f"AV_{prefix}_{k.upper()}", "") for k in ("issuer", "client_id", "client_secret")}
    return env if all(env.values()) else None


@pytest.fixture(params=sorted(PROVIDERS))
def hosted(request, db, scoped_users, monkeypatch):
    cfg = settings(PROVIDERS[request.param])
    if cfg is None:
        pytest.skip(f"AV_{PROVIDERS[request.param]}_ISSUER / _CLIENT_ID / _CLIENT_SECRET are not set")
    monkeypatch.setenv("AV_SECRET_KEY", "live-idp-secret-key")
    monkeypatch.setenv("AV_PUBLIC_URL", "http://testserver")
    made = db.post("/api/sso-providers", headers=ADMIN, json={
        "kind": "oidc", "name": request.param, "config": {**cfg, "jit_provisioning": True}})
    assert made.status_code == 200, made.text
    return request.param, cfg, made.json()["id"]


pytestmark = pytest.mark.live_idp


def test_discovery_document_matches_the_configured_issuer(hosted):
    _, cfg, _ = hosted
    meta = requests.get(cfg["issuer"].rstrip("/") + "/.well-known/openid-configuration", timeout=20).json()
    assert meta["issuer"].rstrip("/") == cfg["issuer"].rstrip("/")
    assert "S256" in meta.get("code_challenge_methods_supported", ["S256"])
    assert meta["jwks_uri"].startswith("https://")


def test_the_authorization_redirect_carries_pkce_state_and_nonce(db, hosted):
    _, cfg, provider = hosted
    start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
    assert start.status_code in (302, 307)
    target = urlsplit(start.headers["location"])
    query = parse_qs(target.query)
    assert start.headers["location"].startswith(cfg["issuer"].split("/oauth2")[0].split("/v2.0")[0].rsplit("/", 1)[0]) or target.scheme == "https"
    assert query["response_type"] == ["code"] and query["client_id"] == [cfg["client_id"]]
    assert query["code_challenge_method"] == ["S256"] and len(query["code_challenge"][0]) >= 43
    assert len(query["state"][0]) >= 16 and len(query["nonce"][0]) >= 16 and "openid" in query["scope"][0].split()
    db.cookies.clear()


def test_a_callback_the_registry_did_not_start_is_refused(db, hosted):
    _, _, provider = hosted
    db.cookies.clear()
    assert db.get(f"/api/auth/oidc/{provider}/callback", params={"code": "x", "state": "y"}, follow_redirects=False).status_code == 400


def test_two_logins_use_different_state_and_nonce(db, hosted):
    _, _, provider = hosted
    seen = []
    for _ in range(2):
        start = db.get(f"/api/auth/oidc/{provider}/login", follow_redirects=False)
        query = parse_qs(urlsplit(start.headers["location"]).query)
        seen.append((query["state"][0], query["nonce"][0], query["code_challenge"][0]))
        db.cookies.clear()
    assert len({s[0] for s in seen}) == 2 and len({s[1] for s in seen}) == 2 and len({s[2] for s in seen}) == 2

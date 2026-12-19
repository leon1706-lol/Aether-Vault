# ruff: noqa: F811
"""SAML login and logout against a REAL Keycloak (docker-compose.keycloak.yml): a signed assertion, replay refusal,
tamper refusal and single logout, with pysaml2 doing the real validation (needs the `xmlsec1` binary).

    docker compose -f docker-compose.keycloak.yml up -d --wait
    AV_LIVE_IDP_URL=http://localhost:8080/realms/av pytest tests/live_idp/test_keycloak_saml.py -m live_idp
"""
import base64
import html
import os
import re
import shutil
import sys
import uuid
from pathlib import Path
from urllib.parse import urljoin

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

pytest.importorskip("saml2")
IDP = os.environ.get("AV_LIVE_IDP_URL", "")
pytestmark = [pytest.mark.live_idp,
              pytest.mark.skipif(not IDP, reason="set AV_LIVE_IDP_URL to run against Keycloak"),
              pytest.mark.skipif(not shutil.which("xmlsec1"), reason="pysaml2 needs the xmlsec1 binary")]
ADMIN = {"Authorization": "Bearer trainer-token-12345"}
KEYCLOAK = IDP.split("/realms/", 1)[0] if IDP else ""
REALM = "av"
PUBLIC = "http://testserver"
FORM = re.compile(r'<form[^>]*action="([^"]+)"[^>]*>', re.I)
FIELD = re.compile(r'name="(SAMLResponse|RelayState)"\s+value="([^"]*)"', re.I)


def kc_admin() -> dict:
    token = requests.post(f"{KEYCLOAK}/realms/master/protocol/openid-connect/token", timeout=20, data={
        "client_id": "admin-cli", "username": "admin", "password": "admin", "grant_type": "password"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def saml_provider(db, scoped_users, monkeypatch):
    monkeypatch.setenv("AV_SECRET_KEY", "live-saml-secret-key")
    monkeypatch.setenv("AV_PUBLIC_URL", PUBLIC)
    monkeypatch.setenv("AV_WEBUI_URL", "http://web.test")
    headers = kc_admin()
    entity = f"av-live-{uuid.uuid4().hex[:8]}"
    holder = {}
    # the provider id is needed for the ACS URL, so the provider is made first with placeholder metadata
    descriptor = requests.get(f"{IDP}/protocol/saml/descriptor", timeout=20).text
    made = db.post("/api/sso-providers", headers=ADMIN, json={"kind": "saml", "name": entity, "config": {
        "idp_metadata_xml": descriptor, "sp_entity_id": entity, "jit_provisioning": True, "trust_email": True}})
    assert made.status_code == 200, made.text
    provider_id = made.json()["id"]
    acs = f"{PUBLIC}/api/auth/saml/{provider_id}/acs"
    created = requests.post(f"{KEYCLOAK}/admin/realms/{REALM}/clients", headers=headers, timeout=20, json={
        "clientId": entity, "protocol": "saml", "enabled": True, "redirectUris": [f"{PUBLIC}/*"], "frontchannelLogout": True,
        "attributes": {"saml_name_id_format": "email", "saml.force.post.binding": "true", "saml.assertion.signature": "true",
                       "saml.server.signature": "true", "saml.client.signature": "false", "saml.authnstatement": "true",
                       "saml.signature.algorithm": "RSA_SHA256",
                       "saml_single_logout_service_url_redirect": f"{PUBLIC}/api/auth/saml/{provider_id}/sls",
                       "saml_assertion_consumer_url_post": acs, "saml_idp_initiated_sso_url_name": entity},
        "protocolMappers": [{"name": "email", "protocol": "saml", "protocolMapper": "saml-user-property-mapper",
                             "config": {"user.attribute": "email", "attribute.name": "email", "attribute.nameformat": "Basic"}}]})
    assert created.status_code == 201, created.text
    holder.update(provider=provider_id, entity=entity, acs=acs)
    yield holder
    found = requests.get(f"{KEYCLOAK}/admin/realms/{REALM}/clients", params={"clientId": entity}, headers=headers, timeout=20).json()
    for item in found:
        requests.delete(f"{KEYCLOAK}/admin/realms/{REALM}/clients/{item['id']}", headers=headers, timeout=20)


def saml_post(entity: str, username: str, password: str, session: requests.Session | None = None) -> dict:
    """Signs in at Keycloak through its IdP-initiated URL and returns the SAMLResponse form it posts back."""
    session = session or requests.Session()
    url = f"{IDP}/protocol/saml/clients/{entity}"
    for _ in range(10):
        page = session.get(url, allow_redirects=False, timeout=20)
        for cookie in session.cookies:
            cookie.secure = False  # the dev IdP is plain HTTP but marks its cookies Secure
        if page.status_code in (301, 302, 303, 307):
            url = urljoin(url, page.headers["location"])
            continue
        break
    assert page.status_code == 200, page.text[:300]
    action = FORM.search(page.text)
    assert action, "Keycloak's login form was not found"
    posted = session.post(html.unescape(action.group(1)), data={"username": username, "password": password},
                          allow_redirects=False, timeout=20)
    for _ in range(5):
        if posted.status_code in (301, 302, 303, 307):
            posted = session.get(urljoin(url, posted.headers["location"]), allow_redirects=False, timeout=20)
        else:
            break
    fields = {name: html.unescape(value) for name, value in FIELD.findall(posted.text)}
    assert "SAMLResponse" in fields, posted.text[:400]
    return fields


def test_a_real_signed_assertion_logs_the_user_in_once(db, saml_provider):
    fields = saml_post(saml_provider["entity"], "alice", "alice-pass")
    first = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"].startswith("http://web.test/#handoff="), first.text
    code = first.headers["location"].split("#handoff=", 1)[1]
    token = db.post("/api/auth/handoff/redeem", json={"code": code}).json()["access_token"]
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).json()["username"]
    replay = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    assert replay.status_code == 400 and "replay" in replay.text
    audit = db.get("/api/admin/audit", params={"action": "auth.saml_login"}, headers=ADMIN).json()
    assert any(row.get("action") == "auth.saml_login" for row in (audit.get("entries") or audit.get("rows") or audit.get("audit") or []))


def test_a_tampered_assertion_is_refused(db, saml_provider):
    fields = saml_post(saml_provider["entity"], "alice", "alice-pass")
    xml = base64.b64decode(fields["SAMLResponse"]).decode("utf-8")
    forged = xml.replace("alice@example.test", "root@example.test")
    assert forged != xml
    fields["SAMLResponse"] = base64.b64encode(forged.encode("utf-8")).decode("ascii")
    refused = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    assert refused.status_code == 400 and "#handoff=" not in refused.headers.get("location", "")


def test_a_relay_state_off_the_web_ui_is_never_followed(db, saml_provider):
    fields = saml_post(saml_provider["entity"], "alice", "alice-pass")
    fields["RelayState"] = "https://evil.example/steal"
    done = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"].startswith("http://web.test/#handoff=")


def test_single_logout_revokes_the_session(db, saml_provider):
    fields = saml_post(saml_provider["entity"], "alice", "alice-pass")
    first = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    token = db.post("/api/auth/handoff/redeem", json={"code": first.headers["location"].split("#handoff=", 1)[1]}).json()["access_token"]
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    name_id = re.search(r"<(?:\w+:)?NameID[^>]*>([^<]+)<", base64.b64decode(fields["SAMLResponse"]).decode("utf-8")).group(1)
    sls = f"/api/auth/saml/{saml_provider['provider']}/sls"
    # Naming a user needs a credential: nobody can sign another user out without one (or the IdP's signature).
    assert db.post(sls, data={"NameID": name_id}).status_code == 401
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert db.post(sls, data={"NameID": name_id}, headers=ADMIN).status_code == 200
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def idp_logout_request(session: requests.Session) -> str:
    """Logs out at Keycloak and returns the signed LogoutRequest URL it sends the browser to on this service."""
    url = f"{IDP}/protocol/openid-connect/logout"
    page = session.get(url, allow_redirects=False, timeout=20)
    for _ in range(10):
        for cookie in session.cookies:
            cookie.secure = False
        if page.status_code in (301, 302, 303, 307):
            url = urljoin(url, page.headers["location"])
            if url.startswith(PUBLIC):
                return url
            page = session.get(url, allow_redirects=False, timeout=20)
            continue
        form = FORM.search(page.text)
        assert form, page.text[:600]
        hidden = dict(re.findall(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page.text, re.I))
        url = urljoin(url, html.unescape(form.group(1)))
        page = session.post(url, data={k: html.unescape(v) for k, v in hidden.items()}, allow_redirects=False, timeout=20)
    raise AssertionError(f"Keycloak never redirected to this service: {page.status_code} {page.text[:600]}")


def test_a_logout_signed_by_the_identity_provider_ends_the_session(db, saml_provider):
    browser = requests.Session()
    fields = saml_post(saml_provider["entity"], "alice", "alice-pass", browser)
    first = db.post(f"/api/auth/saml/{saml_provider['provider']}/acs", data=fields, follow_redirects=False)
    token = db.post("/api/auth/handoff/redeem", json={"code": first.headers["location"].split("#handoff=", 1)[1]}).json()["access_token"]
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    signed = idp_logout_request(browser)
    assert "SAMLRequest=" in signed and "Signature=" in signed
    path = signed[len(PUBLIC):]
    assert db.get(path.replace("SigAlg=", "RelayState=forged&SigAlg="), follow_redirects=False).status_code == 400
    ended = db.get(path, follow_redirects=False)
    assert ended.status_code in (200, 302), ended.text
    assert db.get("/api/auth/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    if ended.status_code == 302:  # Keycloak accepts the answer and finishes its own logout
        assert browser.get(ended.headers["location"], allow_redirects=False, timeout=20).status_code in (200, 302, 303)


def test_the_sp_metadata_lists_the_assertion_consumer_service(db, saml_provider):
    meta = db.get(f"/api/auth/saml/{saml_provider['provider']}/metadata")
    assert meta.status_code == 200 and saml_provider["acs"] in meta.text

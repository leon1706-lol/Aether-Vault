# ruff: noqa: F811
"""SAML SP routes (metadata, ACS, SLS) against the live test server, with pysaml2's response parsing faked."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

pytest.importorskip("saml2")
pytest.importorskip("cryptography")

ADMIN = {"Authorization": "Bearer trainer-token-12345"}
IDP_XML = """<?xml version="1.0"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID="https://idp.example.com/meta">
  <md:IDPSSODescriptor protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <md:SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.example.com/sso"/>
  </md:IDPSSODescriptor>
</md:EntityDescriptor>"""


@pytest.fixture
def provider(db, scoped_users, monkeypatch):
    monkeypatch.setenv("AV_SECRET_KEY", "test-secret-key-for-saml")
    monkeypatch.setenv("AV_PUBLIC_URL", "http://av.test")
    monkeypatch.setenv("AV_WEBUI_URL", "http://web.test")
    made = db.post("/api/sso-providers", headers=ADMIN, json={
        "kind": "saml", "name": "okta", "config": {"idp_metadata_xml": IDP_XML, "claims": {"groups": "memberOf"}, "jit_provisioning": True, "group_role_map": {"ml": "reviewer"}}})
    assert made.status_code == 200, made.text
    return made.json()["id"]


class FakeSPConfig:
    """pysaml2 shells out to xmlsec1 when loading a config; the settings dict is what matters here."""

    def __init__(self):
        self.settings = None

    def load(self, settings):
        self.settings = settings
        self.entityid = settings["entityid"]


@pytest.fixture(autouse=True)
def no_xmlsec(monkeypatch):
    from python.av_server import sso_saml

    monkeypatch.setattr(sso_saml, "SPConfig", FakeSPConfig)
    monkeypatch.setattr(sso_saml, "entity_descriptor", lambda cfg: f"<EntityDescriptor id='{cfg.entityid}'/>")
    monkeypatch.setattr(sso_saml.Saml2Client, "__init__", lambda self, config=None: None)


def fake_response(monkeypatch, *, assertion_id="a-1", subject="subj-1", ava=None, none=False, boom=False):
    from python.av_server import sso_saml

    def parse(self, response, binding):
        if boom:
            raise ValueError("bad signature")
        if none:
            return None
        return SimpleNamespace(assertion=SimpleNamespace(id=assertion_id) if assertion_id else None, in_response_to=f"irt-{__import__('uuid').uuid4().hex}",
                               get_subject=lambda: SimpleNamespace(text=subject),
                               ava=ava if ava is not None else {"email": ["pat@example.com"], "displayName": ["Pat"], "memberOf": ["ml"]})

    monkeypatch.setattr(sso_saml.Saml2Client, "parse_authn_request_response", parse)


def test_metadata_for_an_enabled_provider(db, provider):
    resp = db.get(f"/api/auth/saml/{provider}/metadata")
    assert resp.status_code == 200 and "EntityDescriptor" in resp.text
    assert db.get("/api/auth/saml/nope/metadata").status_code == 404


def test_sp_config_needs_idp_metadata(monkeypatch):
    from fastapi import HTTPException

    from python.av_server import sso_saml

    with pytest.raises(HTTPException) as err:
        sso_saml._sp_config("p", {}, "http://x")
    assert err.value.status_code == 500
    assert sso_saml._sp_config("p", {"idp_metadata_xml": IDP_XML, "sp_entity_id": "urn:sp"}, "http://x").entityid == "urn:sp"
    remote = sso_saml._sp_config("p", {"idp_metadata_url": "http://idp/meta"}, "http://x")
    assert remote.settings["metadata"] == {"remote": [{"url": "http://idp/meta"}]}
    assert remote.entityid == "http://x/api/auth/saml/p/metadata"


def test_acs_rejects_bad_requests(db, provider, monkeypatch):
    url = f"/api/auth/saml/{provider}/acs"
    assert db.post(url, data={}).status_code == 400
    fake_response(monkeypatch, boom=True)
    assert "Invalid SAML response" in db.post(url, data={"SAMLResponse": "x"}).text
    fake_response(monkeypatch, none=True)
    assert db.post(url, data={"SAMLResponse": "x"}).status_code == 400
    assert db.post("/api/auth/saml/missing/acs", data={"SAMLResponse": "x"}).status_code == 404


def test_acs_logs_in_once_and_rejects_replays(db, provider, monkeypatch):
    import uuid

    url = f"/api/auth/saml/{provider}/acs"
    assertion = f"assertion-{uuid.uuid4().hex}"
    fake_response(monkeypatch, assertion_id=assertion)
    first = db.post(url, data={"SAMLResponse": "x", "RelayState": "https://evil.example/"}, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"].startswith("http://web.test/#handoff=")
    again = db.post(url, data={"SAMLResponse": "x"}, follow_redirects=False)
    assert again.status_code == 400 and "replay" in again.text
    fake_response(monkeypatch, assertion_id=None)
    ok = db.post(url, data={"SAMLResponse": "x", "RelayState": "http://web.test/run?x=1"}, follow_redirects=False)
    assert ok.status_code == 303 and "/run#handoff=" in ok.headers["location"]


def test_acs_refuses_when_provisioning_fails(db, provider, monkeypatch):
    from python.av_server import sso_saml

    async def refuse(*a, **k):
        raise sso_saml.SsoProvisioningError("jit_off", "no linked account")

    monkeypatch.setattr(sso_saml, "upsert_user_from_claims", refuse)
    fake_response(monkeypatch, assertion_id=None)
    resp = db.post(f"/api/auth/saml/{provider}/acs", data={"SAMLResponse": "x"})
    assert resp.status_code == 403 and "no linked account" in resp.text


def test_sls_is_best_effort(db, provider, monkeypatch):
    assert db.get(f"/api/auth/saml/{provider}/sls", headers=ADMIN).text == "Logged out"
    assert db.post(f"/api/auth/saml/{provider}/sls", data={"NameID": "nobody"}, headers=ADMIN).status_code == 200
    fake_response(monkeypatch, assertion_id=None, subject="subj-sls")
    assert db.post(f"/api/auth/saml/{provider}/acs", data={"SAMLResponse": "x"}, follow_redirects=False).status_code == 303
    assert db.get(f"/api/auth/saml/{provider}/sls", params={"NameID": "subj-sls"}, headers=ADMIN).status_code == 200


def test_sls_is_not_reachable_without_a_credential(db, provider):
    assert db.get(f"/api/auth/saml/{provider}/sls", params={"NameID": "x"}).status_code == 401


def test_single_logout_needs_user_administration_rights(db, provider):
    reader = {"Authorization": "Bearer reader-token-12345"}
    refused = db.post(f"/api/auth/saml/{provider}/sls", data={"NameID": "someone@example.test"}, headers=reader)
    assert refused.status_code == 403
    assert db.post(f"/api/auth/saml/{provider}/sls", data={"NameID": "someone@example.test"}, headers=ADMIN).status_code == 200

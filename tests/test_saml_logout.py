# ruff: noqa: F811
"""IdP-initiated single logout: only the identity provider's signature ends a session without a credential."""
import base64
import datetime
import sys
import uuid
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401
from test_server_saml import fake_response, no_xmlsec, provider  # noqa: E402,F401

pytest.importorskip("saml2")
crypto_x509 = pytest.importorskip("cryptography.x509")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa  # noqa: E402

from av_server import saml_logout  # noqa: E402

IDP = "https://idp.example.com/meta"
RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"


def certificate(key) -> str:
    name = crypto_x509.Name([crypto_x509.NameAttribute(crypto_x509.NameOID.COMMON_NAME, "idp")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (crypto_x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    return base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CERT = certificate(KEY)


def stamp(offset: int = 0) -> str:
    when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset)
    return when.strftime("%Y-%m-%dT%H:%M:%S.123Z")


def request_query(destination, *, name_id="subj-1", issuer=IDP, key=KEY, sig_alg=RSA_SHA256, offset=0,
                  extra="", relay="back", tag="LogoutRequest", request_id=None, body=None):
    name = f"<saml:NameID>{name_id}</saml:NameID>" if name_id else ""
    xml = body or (
        f'<samlp:{tag} xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
        f'ID="{request_id or uuid.uuid4().hex}" Version="2.0" IssueInstant="{stamp(offset)}" Destination="{destination}" {extra}>'
        f"<saml:Issuer>{issuer}</saml:Issuer>{name}</samlp:{tag}>")
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    params = {"SAMLRequest": base64.b64encode(packer.compress(xml.encode()) + packer.flush()).decode()}
    if relay:
        params["RelayState"] = relay
    params["SigAlg"] = sig_alg
    signed = urlencode(params)
    signature = key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
    return signed + "&" + urlencode({"Signature": base64.b64encode(signature).decode()})


HERE = "http://av.test/api/auth/saml/p/sls"


def certs_for(issuer):
    return [CERT] if issuer == IDP else []


def test_a_signed_request_is_accepted():
    got = saml_logout.verify(request_query(HERE), certs_for, HERE)
    assert (got.name_id, got.issuer, got.relay_state) == ("subj-1", IDP, "back")


@pytest.mark.parametrize("change, reason", [
    ({"sig_alg": "http://www.w3.org/2000/09/xmldsig#rsa-sha1"}, "supported algorithm"),
    ({"issuer": "https://evil.example"}, "does not match"),
    ({"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)}, "does not match"),
    ({"offset": -3600}, "too old"),
    ({"offset": 3600}, "too old"),
    ({"extra": 'NotOnOrAfter="2000-01-01T00:00:00Z"'}, "expired"),
    ({"name_id": ""}, "names no user"),
    ({"tag": "AuthnRequest"}, "not a LogoutRequest"),
    ({"body": "<not xml"}, "cannot be read"),
    ({"body": "<a>" + "x" * 70_000 + "</a>"}, "too large"),
    ({"body": '<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'}, "cannot be read"),
])
def test_a_bad_request_is_refused_with_a_fixed_reason(change, reason):
    with pytest.raises(saml_logout.LogoutError, match=reason):
        saml_logout.verify(request_query(HERE, **change), certs_for, HERE)


def test_tampering_after_signing_is_refused():
    query = request_query(HERE)
    for tampered in (query.replace("RelayState=back", "RelayState=else"), query + "&RelayState=twice",
                     query.split("&Signature=")[0] + "&Signature=%%%", query.split("&Signature=")[0]):
        with pytest.raises(saml_logout.LogoutError):
            saml_logout.verify(tampered, certs_for, HERE)


@pytest.mark.parametrize("alias", ["SAML%52equest", "Sig%41lg", "Relay%53tate", "%53ignature"])
def test_an_encoded_twin_of_a_parameter_cannot_replace_the_signed_one(alias):
    # A user holds a genuine signed logout of their own; the forged XML names someone else.
    genuine = request_query(HERE)
    forged = request_query(HERE, name_id="someone-else").split("&")[0].split("=", 1)[1]
    with pytest.raises(saml_logout.LogoutError, match="encoded or repeated"):
        saml_logout.verify(f"{genuine}&{alias}={forged}", certs_for, HERE)


def test_a_request_for_another_service_provider_is_refused():
    with pytest.raises(saml_logout.LogoutError, match="someone else"):
        saml_logout.verify(request_query("https://other.example/sls"), certs_for, HERE)


def test_a_non_rsa_idp_key_and_an_unreadable_time_are_refused():
    other = certificate(ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(saml_logout.LogoutError):
        saml_logout.verify(request_query(HERE), lambda issuer: [other], HERE)
    bad = request_query(HERE, body=(
        f'<samlp:LogoutRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
        f'ID="x" IssueInstant="yesterday" Destination="{HERE}"><saml:Issuer>{IDP}</saml:Issuer></samlp:LogoutRequest>'))
    with pytest.raises(saml_logout.LogoutError, match="unreadable time"):
        saml_logout.verify(bad, certs_for, HERE)


def test_the_response_answers_the_request():
    got = saml_logout.verify(request_query(HERE, request_id="req-7"), certs_for, HERE)
    url = saml_logout.response_url("https://idp.example.com/slo?x=1", got, "urn:sp")
    query = parse_qs(urlsplit(url).query)
    xml = zlib.decompress(base64.b64decode(query["SAMLResponse"][0]), -15).decode()
    assert query["x"] == ["1"] and query["RelayState"] == ["back"]
    assert 'InResponseTo="req-7"' in xml and "status:Success" in xml and "<saml:Issuer>urn:sp</saml:Issuer>" in xml


def test_the_metadata_lookup_tolerates_unknown_issuers_and_missing_logout_services():
    from types import SimpleNamespace

    from python.av_server import sso_saml

    def missing(*args):
        raise KeyError(args[0])

    assert sso_saml._idp_signing(SimpleNamespace(metadata=SimpleNamespace(certs=missing)), IDP) == ([], None)
    store = SimpleNamespace(certs=lambda *a: [("name", "A"), "B"], single_logout_service=missing)
    assert sso_saml._idp_signing(SimpleNamespace(metadata=store), IDP) == (["A", "B"], None)


def test_the_route_ends_the_session_once_without_a_credential(db, provider, monkeypatch):
    from python.av_server import sso_saml

    monkeypatch.setattr(sso_saml, "_idp_signing", lambda cfg, issuer: (certs_for(issuer), "https://idp.example.com/slo"))
    subject = f"subj-{uuid.uuid4().hex}"
    fake_response(monkeypatch, assertion_id=uuid.uuid4().hex, subject=subject)
    done = db.post(f"/api/auth/saml/{provider}/acs", data={"SAMLResponse": "x"}, follow_redirects=False)
    token = db.post("/api/auth/handoff/redeem",
                    json={"code": done.headers["location"].split("#handoff=", 1)[1]}).json()["access_token"]
    who = {"Authorization": f"Bearer {token}"}
    assert db.get("/api/auth/whoami", headers=who).status_code == 200
    sls = f"/api/auth/saml/{provider}/sls"
    destination = f"http://av.test{sls}"

    forged = request_query(destination, name_id=subject, key=rsa.generate_private_key(public_exponent=65537, key_size=2048))
    assert db.get(f"{sls}?{forged}").status_code == 400
    assert db.get("/api/auth/whoami", headers=who).status_code == 200
    assert db.get(sls, params={"NameID": subject}).status_code == 401

    query = request_query(destination, name_id=subject)
    ended = db.get(f"{sls}?{query}", follow_redirects=False)
    assert ended.status_code == 302 and ended.headers["location"].startswith("https://idp.example.com/slo?SAMLResponse=")
    assert db.get("/api/auth/whoami", headers=who).status_code == 401
    assert "replay" in db.get(f"{sls}?{query}").text
    monkeypatch.setattr(sso_saml, "_idp_signing", lambda cfg, issuer: (certs_for(issuer), None))
    nobody = db.get(f"{sls}?{request_query(destination, name_id='nobody')}")
    assert nobody.status_code == 200 and nobody.text == "Logged out"

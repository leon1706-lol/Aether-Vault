"""IdP-initiated SAML single logout (HTTP-Redirect binding). The request arrives through the user's browser with no
credential, so the IdP's signature over the query string is the only thing that authorises it."""
from __future__ import annotations

import base64
import binascii
import datetime
import re
import uuid
import zlib
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote_plus, urlencode
from xml.sax.saxutils import quoteattr, escape

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

_SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
_SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
_ALGORITHMS = {  # SHA-1 is deliberately absent
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256": hashes.SHA256,
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha384": hashes.SHA384,
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha512": hashes.SHA512,
}
MAX_XML = 64 * 1024
SKEW = datetime.timedelta(minutes=5)


class LogoutError(ValueError):
    """Why a LogoutRequest was refused; fixed text, safe to return."""


@dataclass(frozen=True)
class LogoutRequest:
    request_id: str
    issuer: str
    name_id: str
    relay_state: str | None


def _signed_octets(raw_query: str) -> bytes:
    """The exact bytes the IdP signed: the parameters as they were sent, in the order the binding fixes."""
    parts: dict[str, str] = {}
    for piece in raw_query.split("&"):
        key = piece.split("=", 1)[0]
        # The values read later are the decoded ones, so a key spelled another way would swap an unsigned value in.
        if key in parts or unquote_plus(key) != key:
            raise LogoutError("a parameter is encoded or repeated")
        parts[key] = piece
    return "&".join(parts[k] for k in ("SAMLRequest", "RelayState", "SigAlg") if k in parts).encode("ascii", "replace")


def _public_key(cert: str) -> rsa.RSAPublicKey:
    der = base64.b64decode(re.sub(r"-----[^-]+-----|\s", "", cert))
    key = x509.load_der_x509_certificate(der).public_key()
    if not isinstance(key, rsa.RSAPublicKey):
        raise LogoutError("the identity provider's signing key is not RSA")
    return key


def _xml(encoded: str):
    from defusedxml.ElementTree import fromstring

    try:
        inflater = zlib.decompressobj(-15)
        data = inflater.decompress(base64.b64decode(encoded, validate=True), MAX_XML)
        if inflater.unconsumed_tail:
            raise LogoutError("the request is too large")
        return fromstring(data)
    except LogoutError:
        raise
    except Exception:  # bad base64, bad deflate, bad or hostile XML
        raise LogoutError("the request cannot be read") from None


def _when(text: str) -> datetime.datetime:
    try:
        plain = re.sub(r"\.\d+", "", text).replace("Z", "+00:00")
        parsed = datetime.datetime.fromisoformat(plain)
    except ValueError:
        raise LogoutError("the request has an unreadable time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def verify(raw_query: str, certs_for, destination: str, now: datetime.datetime | None = None) -> LogoutRequest:
    """Checks signature, issuer, destination and freshness. `certs_for(issuer)` returns that IdP's signing
    certificates, empty for an unknown one."""
    octets = _signed_octets(raw_query)
    params = dict(parse_qsl(raw_query, keep_blank_values=True))
    algorithm = _ALGORITHMS.get(params.get("SigAlg", ""))
    if algorithm is None or not params.get("Signature") or not params.get("SAMLRequest"):
        raise LogoutError("the request is not signed with a supported algorithm")
    root = _xml(params["SAMLRequest"])
    if root.tag != f"{{{_SAMLP}}}LogoutRequest":
        raise LogoutError("not a LogoutRequest")
    issuer = (root.findtext(f"{{{_SAML}}}Issuer") or "").strip()
    certs = certs_for(issuer) if issuer else []
    try:
        signature = base64.b64decode(params["Signature"], validate=True)
    except binascii.Error:
        raise LogoutError("the signature cannot be read") from None
    for cert in certs:
        try:
            _public_key(cert).verify(signature, octets, padding.PKCS1v15(), algorithm())
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise LogoutError("the signature does not match the identity provider")
    if root.get("Destination") != destination:
        raise LogoutError("the request was addressed to someone else")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if abs(now - _when(root.get("IssueInstant", ""))) > SKEW:
        raise LogoutError("the request is too old or from the future")
    if root.get("NotOnOrAfter") and now >= _when(root.get("NotOnOrAfter")) + SKEW:
        raise LogoutError("the request has expired")
    name_id = (root.findtext(f"{{{_SAML}}}NameID") or "").strip()
    if not name_id or not root.get("ID"):
        raise LogoutError("the request names no user")
    return LogoutRequest(root.get("ID"), issuer, name_id, params.get("RelayState"))


def response_url(slo_url: str, request: LogoutRequest, sp_entity_id: str) -> str:
    """Where to send the browser so the IdP can finish its logout."""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = (f'<samlp:LogoutResponse xmlns:samlp="{_SAMLP}" xmlns:saml="{_SAML}" ID="_{uuid.uuid4().hex}" Version="2.0" '
           f'IssueInstant="{now}" Destination={quoteattr(slo_url)} InResponseTo={quoteattr(request.request_id)}>'
           f'<saml:Issuer>{escape(sp_entity_id)}</saml:Issuer><samlp:Status><samlp:StatusCode '
           'Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status></samlp:LogoutResponse>')
    deflater = zlib.compressobj(9, zlib.DEFLATED, -15)
    query = {"SAMLResponse": base64.b64encode(deflater.compress(xml.encode()) + deflater.flush()).decode()}
    if request.relay_state:
        query["RelayState"] = request.relay_state
    return f"{slo_url}{'&' if '?' in slo_url else '?'}{urlencode(query)}"



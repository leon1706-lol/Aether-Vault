"""What the authority of a cache fabric does: certify its nodes and sign grants. The same code serves a Lite group owner
(a node) and a registry (AV Main)."""
from __future__ import annotations

import datetime
import json
import ssl
import hashlib
from collections.abc import Mapping
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.x509.oid import NameOID

SERVER_NAME = "av-peer"  # every node certificate carries it: identity is the certificate, not a host name
GRANT_SECONDS = 900
_GRANT_FIELDS = ("project", "commit", "issued", "expires")


def _name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


def _builder(subject: str, issuer: x509.Name, public: ec.EllipticCurvePublicKey) -> x509.CertificateBuilder:
    now = datetime.datetime.now(datetime.timezone.utc)
    return (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(issuer).public_key(public)
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650)))


def _private_pem(key: Any) -> str:
    return str(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode("ascii"))


def _pem(cert: x509.Certificate) -> str:
    return str(cert.public_bytes(serialization.Encoding.PEM).decode("ascii"))


def new_authority() -> tuple[str, str]:
    """(certificate, private key) of a new certificate authority for one group."""
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (_builder("av-authority", _name("av-authority"), key.public_key())
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .sign(key, hashes.SHA256()))
    return _pem(cert), _private_pem(key)


def new_node_key() -> tuple[str, str]:
    """(private key, public key) of a node; only the public one is sent to the authority."""
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return _private_pem(key), public.decode("ascii")


def _issuer_key_id(ca: x509.Certificate) -> x509.AuthorityKeyIdentifier:
    """Names the authority's key the way the authority does: tools differ in how they derive the identifier (Go 1.25,
    and so newer Helm, no longer uses SHA-1), and a certificate that names another one is not accepted."""
    try:
        own = ca.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
    except x509.ExtensionNotFound:
        return x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key())  # type: ignore[arg-type]
    return x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(own)


def signed_by(cert_pem: str, authority_cert: str) -> bool:
    """Whether this authority issued that certificate."""
    cert = x509.load_pem_x509_certificate(cert_pem.encode("ascii"))
    try:
        cert.verify_directly_issued_by(x509.load_pem_x509_certificate(authority_cert.encode("ascii")))
    except Exception:  # another name, another key, or a signature that does not fit
        return False
    return True


def certify(authority_cert: str, authority_key: str, node_public: str) -> str:
    """The node's certificate. Raises ValueError for anything but an EC public key."""
    public = serialization.load_pem_public_key(node_public.encode("ascii"))
    if not isinstance(public, ec.EllipticCurvePublicKey):
        raise ValueError("a node needs an EC key")
    signer = serialization.load_pem_private_key(authority_key.encode("ascii"), None)
    ca = x509.load_pem_x509_certificate(authority_cert.encode("ascii"))
    cert = (_builder("av-node", ca.subject, public)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER_NAME)]), critical=False)
            .add_extension(_issuer_key_id(ca), critical=False)
            .sign(signer, hashes.SHA256()))  # type: ignore[arg-type]
    return _pem(cert)


def fingerprint(cert_pem: str) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem)).hexdigest()


def new_signer() -> tuple[str, str]:
    """(private, public) hex of the key that signs grants."""
    key = ed25519.Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private.hex(), public.hex()


def _body(grant: Mapping[str, Any]) -> bytes:
    return json.dumps([grant[field] for field in _GRANT_FIELDS], separators=(",", ":")).encode()


def sign_grant(private: str, project: str, commit: str, now: int, seconds: int = GRANT_SECONDS) -> dict[str, Any]:
    grant: dict[str, Any] = {"project": project, "commit": commit, "issued": now, "expires": now + min(seconds, GRANT_SECONDS)}
    grant["signature"] = ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private)).sign(_body(grant)).hex()
    return grant


def grant_is_signed(public: str, grant: object) -> bool:
    """Whether `grant` carries the authority's signature over exactly its fields."""
    if not isinstance(grant, dict) or not all(isinstance(grant.get(f), str) for f in ("project", "commit", "signature")):
        return False
    if not all(type(grant.get(f)) is int for f in ("issued", "expires")):
        return False
    try:
        key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(public))
        key.verify(bytes.fromhex(grant["signature"]), _body(grant))
    except (ValueError, InvalidSignature):
        return False
    return True

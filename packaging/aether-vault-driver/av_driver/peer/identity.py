"""This computer's certificate for peer connections (TLS 1.3, both sides pinned or signed by the cluster's authority)."""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import os
import ssl
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

from av_driver.errors import DriverError

SERVER_NAME = "av-peer"  # every peer certificate carries it: identity is the pinned certificate, not a host name


@dataclass(frozen=True)
class Identity:
    cert: Path
    key: Path
    fingerprint: str


def fingerprint_of(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def pem_fingerprint(pem: str) -> str:
    try:
        return fingerprint_of(ssl.PEM_cert_to_DER_cert(pem))
    except ValueError as exc:
        raise DriverError("validation", "not a certificate") from exc


def _key_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def _write_private(path: Path, data: bytes) -> None:
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(data)


def _builder(subject: x509.Name, issuer: x509.Name, key: ec.EllipticCurvePrivateKey) -> x509.CertificateBuilder:
    now = datetime.datetime.now(datetime.timezone.utc)
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER_NAME)]), critical=False))


def _name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


def _self_signed(key: ec.EllipticCurvePrivateKey) -> x509.Certificate:
    return _builder(_name("av-peer"), _name("av-peer"), key).sign(key, hashes.SHA256())


def _signed(key: ec.EllipticCurvePrivateKey, ca: x509.Certificate,
            signer: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> x509.Certificate:
    return (_builder(_name("av-node"), ca.subject, key)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False)
            .sign(signer, hashes.SHA256()))


def make(folder: Path, authority: tuple[Path, Path] | None = None) -> Identity:
    """The identity in `folder`, made on first use. With `authority` (certificate, key) it is signed by that authority."""
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    if not (cert_path.exists() and key_path.exists()):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        if authority is None:
            cert = _self_signed(key)  # its own trust anchor: the other side accepts exactly this certificate
        else:
            ca = x509.load_pem_x509_certificate(authority[0].read_bytes())
            signer = serialization.load_pem_private_key(authority[1].read_bytes(), None)
            if not isinstance(signer, (ec.EllipticCurvePrivateKey, rsa.RSAPrivateKey)):
                raise DriverError("validation", "the authority needs an EC or RSA key")
            cert = _signed(key, ca, signer)
        _write_private(key_path, _key_bytes(key))
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return Identity(cert_path, key_path, pem_fingerprint(cert_path.read_text()))


def make_authority(folder: Path) -> tuple[Path, Path]:
    """A certificate authority for a group of nodes: (certificate, key), made on first use."""
    cert_path, key_path = folder / "ca.pem", folder / "ca-key.pem"
    if not (cert_path.exists() and key_path.exists()):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (_builder(_name("av-authority"), _name("av-authority"), key)
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                .sign(key, hashes.SHA256()))
        _write_private(key_path, _key_bytes(key))
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def server_context(identity: Identity, trusted: str) -> ssl.SSLContext:
    """A client certificate is optional, so that a first pairing is possible; one that is shown must be in `trusted`."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(identity.cert, identity.key)
    context.verify_mode = ssl.CERT_OPTIONAL
    if trusted:
        context.load_verify_locations(cadata=trusted)
    return context


def client_context(identity: Identity | None, trusted: str | None) -> ssl.SSLContext:
    """Verifies the server against `trusted` (its pinned certificate, or the cluster's authority). Without `trusted` the
    caller must compare the fingerprint itself (pairing)."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    if trusted is None:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    else:
        context.load_verify_locations(cadata=trusted)
    if identity is not None:
        context.load_cert_chain(identity.cert, identity.key)
    return context


def check_address(host: str) -> None:
    """Peer servers listen on a named private or loopback address only."""
    from av_driver.rules import peer

    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise DriverError("validation", f"'{host}' is not an IP address") from exc
    if not peer.may_listen(address.is_private, address.is_loopback, address.is_unspecified):
        raise DriverError("validation", f"{host} is not a private network address: peers are never reached over the internet "
                                        "or on every interface")

"""casobj.py — content-addressed CAS objects for non-file RSI artifacts (v1.3.1).
Canonical sorted-keys JSON -> sha256 id -> a CAS object under `.av/objects/<hh>/<rest>`,
referenced by id from a commit payload or another object. Every RSI artifact (improver
manifest, change set, policy pack, eval suite, plan, budget, lessons object, tool
manifest, action log) uses this same shape.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
from pathlib import Path

DEFAULT_EXCLUDE = ("signature",)


def canonical_bytes(doc: dict, exclude: tuple = DEFAULT_EXCLUDE) -> bytes:
    """Sorted-keys JSON of `doc` minus `exclude` — the one canonicalization rule every
    CAS object (and, via `signing.canonical_commit_bytes`, every commit) shares."""
    canon = {k: v for k, v in doc.items() if k not in exclude}
    return json.dumps(canon, sort_keys=True).encode("utf-8")


def object_id(doc: dict, exclude: tuple = ()) -> str:
    """Content-addressed id: sha256 of the stored bytes, so the id the registry checks an upload
    against is the id the object was written under. The signature is part of those bytes;
    `verify_object` still checks it over the signature-less canonical form."""
    return hashlib.sha256(canonical_bytes(doc, exclude=exclude)).hexdigest()


def object_path(repo_root: Path, oid: str) -> Path:
    return repo_root / ".av" / "objects" / oid[:2] / oid[2:]


def write_object(repo_root: Path, doc: dict, exclude: tuple = ()) -> str:
    """Writes `doc` to the CAS and returns its id. An existing file under that id is kept only
    if its bytes still hash to it; a damaged one is replaced."""
    data = canonical_bytes(doc, exclude=exclude)
    oid = hashlib.sha256(data).hexdigest()
    path = object_path(repo_root, oid)
    if path.exists():
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() == oid:
                return oid
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return oid


def read_object(repo_root: Path, oid: str) -> dict | None:
    """The document stored under `oid`, or None if it is absent, malformed, or its bytes no
    longer hash to `oid` (callers treat None as "fetch it again"). Local objects written before
    signatures became part of the id are still accepted when they match the old rule."""
    path = object_path(repo_root, oid)
    try:
        from av_server import objcodec

        data = b"".join(objcodec.iter_object(path))
        doc = json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    if hashlib.sha256(data).hexdigest() == oid:
        return doc
    if "signature" in doc and hashlib.sha256(canonical_bytes(doc, exclude=DEFAULT_EXCLUDE)).hexdigest() == oid:
        return doc
    return None


def sign_object(doc: dict, repo_root: Path) -> dict | None:
    """Signs `doc`'s canonical bytes with this repo's ed25519 key (`signing.py`). Returns
    the signature blob, or None when no key is configured — signing here is opt-in."""
    from . import signing

    priv_path = signing.private_key_path(repo_root)
    if not priv_path.exists():
        return None
    try:
        serialization, _, _ = signing._crypto()
    except signing.SigningUnavailable:
        return None

    key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    pub_hex = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()
    sig = key.sign(canonical_bytes(doc))
    return {
        "algo": signing.ALGO,
        "public_key": pub_hex,
        "sig": base64.b64encode(sig).decode("ascii"),
        "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def verify_object(doc: dict) -> tuple[bool, str]:
    """Verifies `doc`'s embedded `signature` over its canonical (signature-excluded) bytes.
    Mirrors `signing.verify_signature()`'s (ok, reason) contract; an unsigned doc isn't a
    failure by itself — callers decide."""
    from . import signing

    signature = doc.get("signature")
    if not isinstance(signature, dict):
        return False, "unsigned"
    if signature.get("algo") != signing.ALGO:
        return False, f"unsupported algo: {signature.get('algo')!r}"
    try:
        serialization, _, Ed25519PublicKey = signing._crypto()
    except signing.SigningUnavailable as exc:
        return False, str(exc)

    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(signature["public_key"]))
    except (KeyError, ValueError, TypeError) as exc:
        return False, f"malformed public key: {exc}"
    try:
        sig = base64.b64decode(signature["sig"], validate=True)
    except Exception as exc:
        return False, f"malformed signature bytes: {exc}"

    from cryptography.exceptions import InvalidSignature

    try:
        pub.verify(sig, canonical_bytes(doc))
    except InvalidSignature:
        return False, "signature mismatch — payload was modified after signing"
    return True, "verified"

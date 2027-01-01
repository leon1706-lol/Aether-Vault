"""signing.py — ed25519 signed commits (v1.2.2). Trust model (SECURITY.md): **tamper
evidence, not a trust network** -- proves the payload wasn't modified after signing, not
who owns the key; no PKI integration. Canonical form is sorted-keys JSON of the commit
payload minus `signature`, computed AFTER the hash so tampering with anything breaks
verification. Storage: `.av/keys/signing.pem`/`.pub`; the `[sign]` extra is only needed
to generate or use keys -- every function degrades gracefully without it.
"""
from __future__ import annotations

import base64
import datetime
import os
from pathlib import Path

from .canonical import canonical_bytes

SIGNING_KEY_PATH = "signing.pem"
PUBLIC_KEY_PATH = "signing.pub"
ALGO = "ed25519"


class SigningUnavailable(RuntimeError):
    """Raised when a caller explicitly needs crypto but the [sign] extra is missing."""


def _crypto():
    try:
        from cryptography.exceptions import InvalidSignature  # noqa: F401
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
            Ed25519PublicKey,
        )

        return serialization, Ed25519PrivateKey, Ed25519PublicKey
    except ImportError as exc:  # pragma: no cover - import-guard proven by tests via stub
        raise SigningUnavailable(
            "cryptography is not installed — run `pip install aether-vault[sign]`."
        ) from exc


def keys_dir(repo_root: Path) -> Path:
    return repo_root / ".av" / "keys"


def private_key_path(repo_root: Path) -> Path:
    return keys_dir(repo_root) / SIGNING_KEY_PATH


def public_key_path(repo_root: Path) -> Path:
    return keys_dir(repo_root) / PUBLIC_KEY_PATH


def has_signing_key(repo_root: Path) -> bool:
    return private_key_path(repo_root).exists()


def generate_keypair(repo_root: Path) -> tuple[Path, Path]:
    """Generates an ed25519 keypair under .av/keys/ (private 0600, public 0644).

    Refuses to overwrite existing keys — losing a signer is worse than typing an
    explicit delete first."""
    serialization, Ed25519PrivateKey, _ = _crypto()

    priv_path = private_key_path(repo_root)
    pub_path = public_key_path(repo_root)
    if priv_path.exists() or pub_path.exists():
        raise FileExistsError(
            f"Signing keys already exist under {keys_dir(repo_root)} — delete them "
            "first if you really want to rotate (rotating invalidates nothing retroactively; "
            "old signatures just verify against their embedded public key)."
        )

    priv_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

    # 0600 on the private key: os.open-with-mode + chmod, best effort on Windows
    # (where POSIX modes are approximated by the CRT; read ACLs still apply).
    fd = os.open(priv_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    try:
        os.chmod(priv_path, 0o600)
    except OSError:  # pragma: no cover - platform-dependent
        pass
    pub_path.write_bytes(pub)
    try:
        os.chmod(pub_path, 0o644)
    except OSError:  # pragma: no cover - platform-dependent
        pass
    return priv_path, pub_path


def load_public_key_hex(repo_root: Path) -> str | None:
    """Hex of THIS repo's public key (for comparing against a signature's embedded one)."""
    p = public_key_path(repo_root)
    if not p.exists():
        return None
    return p.read_bytes().hex()


def fingerprint(public_key_bytes: bytes) -> str:
    """Stable, short, human-comparable identifier for a public key: sha256 rendered as
    the first 16 hex chars in xxxx:xxxx:xxxx:xxxx groups. Not a trust claim -- a matching
    fingerprint says nothing about who controls the key."""
    import hashlib

    return format_fingerprint(hashlib.sha256(public_key_bytes).hexdigest())


def format_fingerprint(digest_hex: str) -> str:
    """First 16 hex characters of `digest_hex` as four groups of four joined by ':'."""
    digest = digest_hex[:16]
    return ":".join(digest[i:i + 4] for i in range(0, 16, 4))


def archived_keys_dir(repo_root: Path) -> Path:
    return keys_dir(repo_root) / "archive"


def list_keys(repo_root: Path) -> list[dict]:
    """Every key this repo knows about -- the active one plus every archived one from a
    previous `rotate`, newest first."""
    entries: list[dict] = []
    pub_path = public_key_path(repo_root)
    if pub_path.exists():
        pub_bytes = pub_path.read_bytes()
        entries.append({
            "fingerprint": fingerprint(pub_bytes),
            "active": True,
            "path": str(pub_path),
            "created_at": datetime.datetime.fromtimestamp(
                pub_path.stat().st_mtime, tz=datetime.timezone.utc).isoformat(),
        })
    archive_dir = archived_keys_dir(repo_root)
    if archive_dir.is_dir():
        # Sorted by the key file's own mtime, the same value `created_at` reports (a directory's mtime can order
        # two keys archived within a millisecond differently).
        archived = [(sub / PUBLIC_KEY_PATH) for sub in archive_dir.iterdir()]
        for archived_pub in sorted((p for p in archived if p.exists()), key=lambda p: p.stat().st_mtime, reverse=True):
            entries.append({
                "fingerprint": fingerprint(archived_pub.read_bytes()),
                "active": False,
                "path": str(archived_pub),
                "created_at": datetime.datetime.fromtimestamp(
                    archived_pub.stat().st_mtime, tz=datetime.timezone.utc).isoformat(),
            })
    return entries


def rotate_keypair(repo_root: Path) -> tuple[Path, Path]:
    """Archives the current keypair under .av/keys/archive/<fingerprint>/, then generates
    a fresh one. Never deletes a private key -- archived keys keep verifying commits
    signed before the rotation."""
    priv_path = private_key_path(repo_root)
    pub_path = public_key_path(repo_root)
    if not priv_path.exists():
        raise FileNotFoundError(
            f"No signing key to rotate at {priv_path} — run `av registry keygen` first."
        )

    pub_bytes = pub_path.read_bytes() if pub_path.exists() else b""
    fp = fingerprint(pub_bytes) if pub_bytes else "unknown"
    dest = archived_keys_dir(repo_root) / fp.replace(":", "")
    dest.mkdir(parents=True, exist_ok=True)
    import shutil

    shutil.move(str(priv_path), str(dest / SIGNING_KEY_PATH))
    if pub_path.exists():
        shutil.move(str(pub_path), str(dest / PUBLIC_KEY_PATH))

    return generate_keypair(repo_root)


def _canonical_timestamp(value) -> str | None:
    """Normalizes an ISO timestamp to one canonical UTC rendering -- the registry echoes
    timestamps without the client's original '+00:00' suffix, so the canonical form is
    computed from the instant, never the spelling."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value  # not a real timestamp: sign verbatim, don't hide mutations
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc).isoformat()


def canonical_commit_bytes(commit_data: dict) -> bytes:
    """Sorted-keys JSON of the commit payload minus `signature`, with the timestamp
    normalized -- the exact bytes signed and verified everywhere. Delegates
    canonicalization to `canonical.canonical_bytes()`, the shared core every CAS object
    signs against."""
    canon = dict(commit_data)
    normalized_ts = _canonical_timestamp(canon.get("timestamp"))
    if normalized_ts is not None:
        canon["timestamp"] = normalized_ts
    return canonical_bytes(canon, exclude=("signature",))


def sign_payload(commit_data: dict, repo_root: Path) -> dict | None:
    """Signs the canonical form with this repo's key. Returns the signature blob, or
    None when no key is configured or the [sign] extra is missing (never raises for
    those two cases — signing must stay best-effort for ordinary commits)."""
    priv_path = private_key_path(repo_root)
    if not priv_path.exists():
        return None
    try:
        serialization, _, _ = _crypto()
    except SigningUnavailable:
        return None

    key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    pub_hex = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()
    sig = key.sign(canonical_commit_bytes(commit_data))
    return {
        "algo": ALGO,
        "public_key": pub_hex,
        "sig": base64.b64encode(sig).decode("ascii"),
        "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def export_signature_blob(commit_hash: str, commit_data: dict) -> dict:
    """A standalone, portable record of one commit's signature, for an external auditor
    who has the commit content but not this repo's config/registry access."""
    import hashlib

    sig = commit_data.get("signature")
    if not isinstance(sig, dict):
        raise ValueError(f"commit {commit_hash} has no signature to export")
    return {
        "hash": commit_hash,
        "algo": sig.get("algo"),
        "public_key": sig.get("public_key"),
        "sig": sig.get("sig"),
        "signed_at": sig.get("signed_at"),
        "fingerprint": fingerprint(bytes.fromhex(sig["public_key"])) if sig.get("public_key") else None,
        "canonical_sha256": hashlib.sha256(canonical_commit_bytes(commit_data)).hexdigest(),
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def verify_detached(commit_data: dict, detached: dict) -> tuple[bool, str]:
    """Verifies a commit against a detached signature record from export_signature_blob(),
    independent of whatever `commit_data["signature"]` already says -- the verifier
    trusts the external record, not the commit source's own claim."""
    import hashlib

    if commit_data.get("hash") != detached.get("hash"):
        return False, (f"hash mismatch: commit is {commit_data.get('hash')!r}, "
                       f"detached record is for {detached.get('hash')!r}")
    merged = dict(commit_data)
    merged["signature"] = {
        "algo": detached.get("algo"), "public_key": detached.get("public_key"),
        "sig": detached.get("sig"), "signed_at": detached.get("signed_at"),
    }
    canonical = canonical_commit_bytes(merged)
    if detached.get("canonical_sha256") and hashlib.sha256(canonical).hexdigest() != detached["canonical_sha256"]:
        return False, "canonical bytes mismatch — commit content differs from what was signed"
    return verify_signature(merged)


def verify_signature(commit_data: dict) -> tuple[bool, str]:
    """Verifies a commit's embedded signature over its canonical form.

    Returns (ok, reason); reason is human-readable in every branch so both the CLI and
    agents get an honest verdict. Commits without a signature are NOT failures here —
    callers decide policy ("unsigned-ok" per the v1.2.2 plan)."""
    signature = commit_data.get("signature")
    if not isinstance(signature, dict):
        return False, "unsigned"
    if signature.get("algo") != ALGO:
        return False, f"unsupported algo: {signature.get('algo')!r}"
    try:
        serialization, _, Ed25519PublicKey = _crypto()
    except SigningUnavailable as exc:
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
        pub.verify(sig, canonical_commit_bytes(commit_data))
    except InvalidSignature:
        return False, "signature mismatch — payload was modified after signing"
    return True, "verified"


def sign_object(doc: dict, repo_root: Path) -> dict | None:
    """Signs `doc`'s canonical bytes with this repo's ed25519 key (`py`). Returns
    the signature blob, or None when no key is configured — signing here is opt-in."""
    priv_path = private_key_path(repo_root)
    if not priv_path.exists():
        return None
    try:
        serialization, _, _ = _crypto()
    except SigningUnavailable:
        return None

    key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    pub_hex = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()
    sig = key.sign(canonical_bytes(doc))
    return {
        "algo": ALGO,
        "public_key": pub_hex,
        "sig": base64.b64encode(sig).decode("ascii"),
        "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def verify_hex(message: str, signature_hex: str, public_key_hex: str) -> bool:
    """One ed25519 signature over `message`, checked with the public key alone; False also without [sign]."""
    try:
        _, _, Ed25519PublicKey = _crypto()
    except SigningUnavailable:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)).verify(bytes.fromhex(signature_hex),
                                                                                message.encode())
        return True
    except Exception:
        return False


def verify_object(doc: dict) -> tuple[bool, str]:
    """Verifies `doc`'s embedded `signature` over its canonical (signature-excluded) bytes.
    Mirrors `verify_signature()`'s (ok, reason) contract; an unsigned doc isn't a
    failure by itself — callers decide."""
    signature = doc.get("signature")
    if not isinstance(signature, dict):
        return False, "unsigned"
    if signature.get("algo") != ALGO:
        return False, f"unsupported algo: {signature.get('algo')!r}"
    try:
        serialization, _, Ed25519PublicKey = _crypto()
    except SigningUnavailable as exc:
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

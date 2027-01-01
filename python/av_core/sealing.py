"""Backup confidentiality and authenticity: passphrase encryption of the dump/archive and an ed25519 signature over
the manifest. Both need the `[sign]` extra's `cryptography`; neither is attempted silently without it."""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

MAGIC = b"AVBK1\n"
CHUNK = 1024 * 1024
SIG_FILE = "manifest.sig"
ENCRYPTION_ENV_VAR = "AV_BACKUP_PASSPHRASE"
ENV_SIGN_KEY = "AV_AUDIT_SIGNING_KEY_PATH"


class BackupSecurityError(RuntimeError):
    """A missing key/passphrase, a wrong passphrase, a tampered file or a bad signature."""


def _need_crypto():
    try:
        import cryptography.hazmat.primitives.ciphers.aead as aead
        import cryptography.hazmat.primitives.kdf.scrypt as scrypt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError as exc:  # pragma: no cover - cryptography ships in every supported install
        raise BackupSecurityError("cryptography is not installed -- pip install 'aether-vault[sign]'.") from exc
    return aead, scrypt, serialization, ed25519


def passphrase() -> str:
    value = os.environ.get(ENCRYPTION_ENV_VAR, "")
    if not value:
        raise BackupSecurityError(f"set ${ENCRYPTION_ENV_VAR} (never passed on the command line) to encrypt or decrypt a backup.")
    return value


def _key(secret: str, salt: bytes) -> bytes:
    _, scrypt, _, _ = _need_crypto()
    return scrypt.Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(secret.encode())


def _nonce(index: int) -> bytes:
    return b"\0" * 8 + struct.pack(">I", index)


def encrypt_file(src: Path, dst: Path, secret: str) -> None:
    """Streams `src` into `dst` as scrypt + AES-256-GCM chunks. Each chunk is authenticated with its index and a
    last-chunk flag, so reordering, dropping or truncating chunks fails on decrypt."""
    aead, _, _, _ = _need_crypto()
    salt = os.urandom(16)
    cipher = aead.AESGCM(_key(secret, salt))
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(MAGIC + salt)
        index, block = 0, fin.read(CHUNK)
        while True:
            following = fin.read(CHUNK)
            last = not following
            sealed = cipher.encrypt(_nonce(index), block, b"L" if last else b"M")
            fout.write(struct.pack(">I", len(sealed)) + sealed)
            if last:
                return
            index, block = index + 1, following


def decrypt_file(src: Path, dst: Path, secret: str) -> None:
    aead, _, _, _ = _need_crypto()
    from cryptography.exceptions import InvalidTag

    with open(src, "rb") as fin:
        head = fin.read(len(MAGIC) + 16)
        if len(head) != len(MAGIC) + 16 or not head.startswith(MAGIC):
            raise BackupSecurityError(f"{src.name} is not an encrypted Aether-Vault backup file.")
        cipher = aead.AESGCM(_key(secret, head[len(MAGIC):]))
        with open(dst, "wb") as fout:
            index = 0
            while True:
                size = fin.read(4)
                if len(size) != 4:
                    raise BackupSecurityError(f"{src.name} is truncated.")
                sealed = fin.read(struct.unpack(">I", size)[0])
                last = not fin.peek(1)
                try:
                    fout.write(cipher.decrypt(_nonce(index), sealed, b"L" if last else b"M"))
                except InvalidTag as exc:
                    raise BackupSecurityError(
                        f"{src.name} did not authenticate: wrong passphrase, or the file was altered or truncated."
                    ) from exc
                if last:
                    return
                index += 1


def _canonical(manifest: dict) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()


def sign_manifest(manifest: dict, key_path: str | os.PathLike | None = None) -> dict | None:
    """Signature record for the manifest, or None when no signing key is configured."""
    path = key_path or os.environ.get(ENV_SIGN_KEY)
    if not path or not Path(path).is_file():
        return None
    _, _, serialization, ed25519 = _need_crypto()
    private = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {
        "alg": "ed25519", "public_key": public.hex(),
        "fingerprint": hashlib.sha256(public).hexdigest()[:16],
        "signature": private.sign(_canonical(manifest)).hex(),
    }


def verify_manifest(manifest: dict, record: dict | None, trusted_key: str | None = None) -> str | None:
    """None when the manifest is validly signed (by `trusted_key` when given), else the reason it is not."""
    if not record:
        return "there is no manifest.sig"
    _, _, _, ed25519 = _need_crypto()
    from cryptography.exceptions import InvalidSignature

    public = record.get("public_key", "")
    if trusted_key and public != trusted_key:
        return "the manifest is signed by a key other than the trusted one"
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(
            bytes.fromhex(record.get("signature", "")), _canonical(manifest))
    except (InvalidSignature, ValueError):
        return "the manifest signature does not match its contents"
    return None

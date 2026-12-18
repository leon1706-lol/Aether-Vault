"""Password hashing (scrypt) and time-based one-time codes, standard library only."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
import struct
import time

MIN_LENGTH, MAX_LENGTH = 10, 128
_N_LOG2, _R, _P = 15, 8, 1
# One hash takes about 32 MB; a burst of logins must not exhaust a small server.
_SLOTS = asyncio.Semaphore(2)


class PasswordError(ValueError):
    """A password that may not be used."""


def check_policy(password: str) -> None:
    if not isinstance(password, str) or not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise PasswordError(f"a password has {MIN_LENGTH} to {MAX_LENGTH} characters")


def _derive(password: str, salt: bytes, n_log2: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** n_log2, r=r, p=p, maxmem=128 * r * 2 ** n_log2 * 2,
                          dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N_LOG2}${_R}${_P}${salt.hex()}${_derive(password, salt, _N_LOG2, _R, _P).hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """Takes the same time for an unknown account (`stored` None) as for a wrong password."""
    if not stored:
        _derive(password, b"\0" * 16, _N_LOG2, _R, _P)
        return False
    try:
        scheme, n_log2, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        actual = _derive(password, bytes.fromhex(salt), int(n_log2), int(r), int(p))
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except ValueError:
        return False


async def hash_async(password: str) -> str:
    async with _SLOTS:
        return await asyncio.to_thread(hash_password, password)


async def verify_async(password: str, stored: str | None) -> bool:
    async with _SLOTS:
        return await asyncio.to_thread(verify_password, password, stored)


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret: str, at: float | None = None, step: int = 30) -> str:
    """RFC 6238 with SHA-1 and six digits, what authenticator apps expect."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    counter = int((time.time() if at is None else at) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def verify_totp(secret: str, code: str, at: float | None = None) -> bool:
    """Accepts the neighbouring 30-second steps, for clocks that drift."""
    now = time.time() if at is None else at
    given = str(code or "").strip()
    return any(hmac.compare_digest(totp_code(secret, now + shift), given) for shift in (-30, 0, 30))

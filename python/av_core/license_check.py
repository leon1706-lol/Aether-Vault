"""License keys: `AVLIC1.<payload>.<ed25519 signature>`, checked offline. Several public keys are allowed, so the
signing key can be replaced without breaking keys that are already out."""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

PREFIX = "AVLIC1"
KEYS_PATH = Path(__file__).with_name("license_keys.json")
MAX_DAYS = 366


class LicenseError(ValueError):
    """`reason`: malformed, unknown_key, bad_signature, too_long, not_yet_valid, expired or wrong_device."""

    def __init__(self, reason: str):
        super().__init__(reason.replace("_", " "))
        self.reason = reason


def public_keys() -> dict[str, str]:
    return json.loads(KEYS_PATH.read_text(encoding="utf-8"))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict, private_key) -> str:
    body = f"{PREFIX}.{_b64(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode())}"
    return f"{body}.{_b64(private_key.sign(body.encode()))}"


def build_payload(*, key_id: str, license_id: str, firm: str, plan: str, users: int, features: list[str],
                  start: datetime, end: datetime, device: str | None = None) -> dict:
    payload = {"kid": key_id, "id": license_id, "firm": firm, "plan": plan, "users": users, "features": features,
               "start": start.strftime("%Y-%m-%dT%H:%M:%S"), "end": end.strftime("%Y-%m-%dT%H:%M:%S")}
    if device:
        payload["device"] = device
    return payload


def read(key: str, keys: dict[str, str] | None = None) -> dict:
    """The payload of a genuine key, with `starts_at` and `ends_at`; dates and device are not judged here."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    parts = "".join((key or "").split()).split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("malformed")
    try:
        payload = json.loads(_unb64(parts[1]))
        signature = _unb64(parts[2])
        starts, ends = datetime.fromisoformat(payload["start"]), datetime.fromisoformat(payload["end"])
        complete = (isinstance(payload["id"], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", payload["id"])
                    and isinstance(payload["users"], int) and isinstance(payload["plan"], str)
                    and isinstance(payload["firm"], str))
    except (ValueError, KeyError, TypeError):
        raise LicenseError("malformed")
    if not complete:
        raise LicenseError("malformed")
    public = (public_keys() if keys is None else keys).get(str(payload.get("kid")))
    if public is None:
        raise LicenseError("unknown_key")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(signature, f"{parts[0]}.{parts[1]}".encode())
    except (InvalidSignature, ValueError):
        raise LicenseError("bad_signature")
    if ends - starts > timedelta(days=MAX_DAYS) or ends <= starts:
        raise LicenseError("too_long")
    return {**payload, "starts_at": starts, "ends_at": ends}


def verify(key: str, now: datetime, devices: tuple[str | None, ...] = (), keys: dict[str, str] | None = None) -> dict:
    """A key that may be used now, on this device."""
    license_ = read(key, keys)
    if now < license_["starts_at"]:
        raise LicenseError("not_yet_valid")
    if now >= license_["ends_at"]:
        raise LicenseError("expired")
    if license_.get("device") and license_["device"] not in devices:
        raise LicenseError("wrong_device")
    return license_

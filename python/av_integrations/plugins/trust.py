"""The store index is one JSON file with an ed25519 signature over its exact bytes."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import PluginRefused

INDEX_SCHEMA = 1
KEY_PATH = Path(__file__).with_name("store_key.pub")


def public_key() -> str:
    """AV's own store key, or the one of a self-hosted store named by `AV_STORE_KEY_FILE`."""
    named = os.environ.get("AV_STORE_KEY_FILE")
    path = Path(named) if named else KEY_PATH
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError) as error:
        raise PluginRefused(f"the store key {path} cannot be read: {error}", reason="signature") from error


def sign(private_pem: bytes, content: bytes) -> str:
    from cryptography.hazmat.primitives import serialization

    key: Any = serialization.load_pem_private_key(private_pem, password=None)
    signature: bytes = key.sign(content)
    return signature.hex()


def open_index(content: bytes, signature: str, key_hex: str | None = None) -> dict[str, Any]:
    """The index, only if the signature over these exact bytes is good."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key_hex or public_key())).verify(
            bytes.fromhex(signature.strip()), content)
    except (InvalidSignature, ValueError) as error:
        raise PluginRefused("the store index is not signed with the store key", reason="signature",
                            next_step="Do not use this index. Check AV_STORE_URL if you set it.") from error
    try:
        index = json.loads(content)
        if index["schema"] != INDEX_SCHEMA:
            raise PluginRefused(f"this AV cannot read store index version {index['schema']}", reason="compatibility",
                                next_step="Update AV.")
        if not all(isinstance(index[name], int) for name in ("serial", "expires")):
            raise ValueError("serial and expires are numbers")
        if not all(isinstance(entry, dict) and isinstance(entry.get("id"), str) for entry in index["plugins"]):
            raise ValueError("every plugin has an id")
    except (ValueError, KeyError, TypeError) as error:
        raise PluginRefused(f"the store index is damaged: {error}", reason="signature") from error
    return dict(index)

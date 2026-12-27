"""Paired peers, shared projects and open pairing codes (`peers.json`)."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.rules import pairing

CODE_SECONDS = 600
PREFIX = "avp1_"
_lock = threading.Lock()


def path() -> Path:
    return driver_home() / "peers.json"


def load() -> dict[str, Any]:
    found = read_versioned(path(), 1, {})
    return {"version": 1, "listen": found.get("listen"), "peers": dict(found.get("peers") or {}),
            "shares": dict(found.get("shares") or {}), "codes": list(found.get("codes") or [])}


@contextmanager
def changing() -> Iterator[dict[str, Any]]:
    with _lock:
        data = load()
        yield data
        driver_home().mkdir(parents=True, exist_ok=True)
        atomic_write_json(path(), data)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_code(address: str, fingerprint: str, clock: Callable[[], float] = time.time) -> str:
    """A code for the other PC: where this one is, its certificate, and a secret that works once within ten minutes."""
    secret = secrets.token_urlsafe(32)
    with changing() as data:
        data["codes"] = [c for c in data["codes"] if pairing.usable(int(clock()), c["expires"], False)]
        data["codes"].append({"hash": _digest(secret), "expires": int(clock()) + CODE_SECONDS})
    body = json.dumps({"a": address, "f": fingerprint, "s": secret}, separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(body).decode().rstrip("=")


def read_code(code: str) -> dict[str, str]:
    try:
        if not code.startswith(PREFIX):
            raise ValueError
        text = code[len(PREFIX):]
        found = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        return {"address": str(found["a"]), "fingerprint": str(found["f"]), "secret": str(found["s"])}
    except (ValueError, KeyError, TypeError) as exc:
        raise DriverError("validation", "this is not a pairing code") from exc


def use_code(secret: str, clock: Callable[[], float] = time.time) -> bool:
    """True once for a code that has not expired; the code is gone afterwards."""
    with changing() as data:
        for code in list(data["codes"]):
            if code["hash"] == _digest(secret):
                data["codes"].remove(code)
                return pairing.usable(int(clock()), code["expires"], False)
    return False


def add_peer(name: str, cert: str, fingerprint: str, address: str) -> str:
    """Records a paired computer; a name already taken gets a number."""
    with changing() as data:
        for existing, peer in data["peers"].items():
            if peer["fingerprint"] == fingerprint:
                data["peers"][existing] = {"cert": cert, "fingerprint": fingerprint, "address": address, "revoked": False}
                return str(existing)
        base = "".join(c for c in name if c.isalnum() or c in "-_.")[:40] or "peer"
        chosen, number = base, 1
        while chosen in data["peers"]:
            number += 1
            chosen = f"{base}-{number}"
        data["peers"][chosen] = {"cert": cert, "fingerprint": fingerprint, "address": address, "revoked": False}
        return chosen


def revoke(name: str) -> None:
    with changing() as data:
        if name not in data["peers"]:
            raise DriverError("not_found", f"no peer is named {name}")
        data["peers"][name]["revoked"] = True


def share(project_id: str, root: str) -> None:
    with changing() as data:
        data["shares"][project_id] = root


def unshare(project_id: str) -> None:
    with changing() as data:
        if data["shares"].pop(project_id, None) is None:
            raise DriverError("not_found", "that project is not shared")


def listen(address: str) -> None:
    with changing() as data:
        data["listen"] = address

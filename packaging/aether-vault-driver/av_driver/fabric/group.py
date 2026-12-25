"""This node's place in a group, and the three kinds of authority it can have: this node itself (the owner of a Lite
group), the owner reached over TLS, or a registry."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from av_driver.core.files import atomic_write_json, driver_home, read_versioned
from av_driver.errors import DriverError
from av_driver.peer import identity, store
from av_driver.rules import fabric as rules
from av_sdk import storage

PREFIX = "avf1_"
TOKEN_SECONDS = 600
HEARTBEAT_SECONDS = 5
_lock = threading.Lock()


def folder() -> Path:
    return driver_home() / "fabric"


def _path() -> Path:
    return folder() / "fabric.json"


def load() -> dict[str, Any] | None:
    """This node's membership, or None."""
    found = read_versioned(_path(), 1, {})
    return found if found.get("role") else None


def save(state: dict[str, Any]) -> None:
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_json(_path(), {**state, "version": 1})


@contextmanager
def changing() -> Iterator[dict[str, Any]]:
    with _lock:
        state = load()
        if state is None:
            raise DriverError("validation", "this computer is in no group: av driver fabric create, or join")
        yield state
        save(state)


def forget() -> None:
    for name in ("fabric.json", "node/cert.pem", "node/key.pem", "authority-key.pem", "signer.hex"):
        for attempt in range(20):
            try:
                (folder() / name).unlink(missing_ok=True)
                break
            except PermissionError:  # pragma: no cover - Windows: the runtime is reading it this very moment
                if attempt == 19:
                    raise
                time.sleep(0.05)


def node_identity() -> identity.Identity:
    cert = folder() / "node" / "cert.pem"
    return identity.Identity(cert, folder() / "node" / "key.pem", identity.pem_fingerprint(cert.read_text(encoding="utf-8")))


def _write_node(key: str, cert: str) -> None:
    (folder() / "node").mkdir(mode=0o700, parents=True, exist_ok=True)
    identity.write_private(folder() / "node" / "key.pem", key.encode())
    identity.write_private(folder() / "node" / "cert.pem", cert.encode())


def create(name: str, listen: str, copies: int = 2) -> dict[str, Any]:
    """A new group with this node as its authority."""
    if load() is not None:
        raise DriverError("validation", "this computer is in a group already: av driver fabric leave first")
    if not 1 <= copies <= 3:
        raise DriverError("validation", "a group keeps 1 to 3 copies of each object")
    authority = storage.fabric_authority()
    ca_cert, ca_key = authority.new_authority()
    signer, signer_public = authority.new_signer()
    key, public = authority.new_node_key()
    cert = authority.certify(ca_cert, ca_key, public)
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_node(key, cert)
    identity.write_private(folder() / "authority-key.pem", ca_key.encode())
    identity.write_private(folder() / "signer.hex", signer.encode())
    state = {"role": "owner", "name": name, "listen": listen, "copies": copies, "authority": ca_cert, "grant_key": signer_public,
             "members": {name: {"address": listen, "fingerprint": authority.fingerprint(cert), "seen": 0, "revoked": False}},
             "tokens": []}
    save(state)
    return state


# -- the owner of a Lite group ----------------------------------------------------------------------------------------

def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_token(clock: Callable[[], float] = time.time) -> str:
    """A one-time token with which another computer joins this group."""
    with changing() as state:
        if state["role"] != "owner":
            raise DriverError("validation", "only the computer that made the group gives out tokens")
        secret = secrets.token_urlsafe(32)
        state["tokens"] = [t for t in state["tokens"] if t["expires"] > int(clock())]
        state["tokens"].append({"hash": _hash(secret), "expires": int(clock()) + TOKEN_SECONDS})
        body = {"a": state["listen"], "f": state["members"][state["name"]]["fingerprint"], "s": secret}
    return PREFIX + base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")


def read_token(token: str) -> dict[str, str]:
    try:
        if not token.startswith(PREFIX):
            raise ValueError
        text = token[len(PREFIX):]
        found = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        return {"address": str(found["a"]), "fingerprint": str(found["f"]), "secret": str(found["s"])}
    except (ValueError, KeyError, TypeError) as exc:
        raise DriverError("validation", "this is not a fabric token") from exc


def member_list(state: dict[str, Any], clock: Callable[[], float] = time.time) -> list[dict[str, Any]]:
    """The owner's view: every node with how long it has been silent. A node gone silent for long is removed."""
    now = int(clock())
    found = []
    for name, member in list(state["members"].items()):
        silent = 0 if name == state["name"] else max(0, now - int(member["seen"]))
        if rules.member_state(silent) == rules.GONE and not member["revoked"]:
            del state["members"][name]
            continue
        found.append({"name": name, "address": member["address"], "fingerprint": member["fingerprint"],
                      "revoked": member["revoked"], "silent_seconds": silent})
    return found


class OwnerAuthority:
    """What the owner answers, for itself and for its members."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock

    def join(self, secret: str, name: str, address: str, public: str) -> dict[str, Any]:
        authority = storage.fabric_authority()
        with changing() as state:
            now = int(self._clock())
            token = next((t for t in state["tokens"] if t["hash"] == _hash(secret) and t["expires"] > now), None)
            if token is None:
                raise DriverError("access_denied", "the token is used up or too old")
            state["tokens"].remove(token)
            chosen, number = "".join(c for c in name if c.isalnum() or c in "-_.")[:40] or "node", 1
            base = chosen
            while chosen in state["members"]:
                number += 1
                chosen = f"{base}-{number}"
            try:
                cert = authority.certify(state["authority"], (folder() / "authority-key.pem").read_text(encoding="utf-8"), public)
            except ValueError as exc:
                raise DriverError("validation", "not a node key") from exc
            state["members"][chosen] = {"address": address, "fingerprint": authority.fingerprint(cert), "seen": now,
                                        "revoked": False}
            return {"name": chosen, "certificate": cert, "authority": state["authority"], "grant_key": state["grant_key"],
                    "copies": state["copies"], "members": member_list(state, self._clock)}

    def heartbeat(self, fingerprint: str, address: str) -> list[dict[str, Any]]:
        with changing() as state:
            member = next((m for m in state["members"].values() if m["fingerprint"] == fingerprint and not m["revoked"]), None)
            if member is None:
                raise DriverError("access_denied", "not a member of this group")
            member["address"], member["seen"] = address or member["address"], int(self._clock())
            return member_list(state, self._clock)

    def revoke(self, name: str) -> None:
        with changing() as state:
            if name not in state["members"] or name == state["name"]:
                raise DriverError("not_found", f"no other node is named {name}")
            state["members"][name]["revoked"] = True

    def shared(self, project: str) -> str:
        root = store.load()["shares"].get(project)
        if root is None:
            raise DriverError("access_denied", "this project is not shared with the group")
        return str(root)

    def grant(self, project: str, commit: str) -> dict[str, Any]:
        """For a shared project and a commit it has."""
        self.holds(project, commit)
        signer = (folder() / "signer.hex").read_text(encoding="utf-8")
        return dict(storage.fabric_authority().sign_grant(signer, project, commit, int(self._clock())))

    def holds(self, project: str, commit: str) -> list[str]:
        found = storage.open_repository(self.shared(project)).commit_digests(commit)
        if not found:
            raise DriverError("not_found", "no such commit in a shared project")
        return sorted(found)


class RegistryAuthority:
    """The registry's routes, with this user's own credential for it."""

    def __init__(self, url: str, token: str | None = None) -> None:
        self.url = url
        self.token = token or storage.credential_for(url) or os.environ.get("AV_ACCESS_TOKEN")

    def _call(self, path: str, body: dict[str, Any] | None = None, method: str = "POST", params: dict[str, str] | None = None) -> Any:
        return storage.fabric_registry(self.url, self.token, path, body, method, params)

    def join(self, name: str, address: str, public: str) -> dict[str, Any]:
        return dict(self._call("/api/fabric/join", {"name": name, "address": address, "public_key": public}))

    def heartbeat(self, name: str, address: str) -> list[dict[str, Any]]:
        return list(self._call("/api/fabric/heartbeat", {"name": name, "address": address})["members"])

    def grant(self, project: str, commit: str) -> dict[str, Any]:
        return dict(self._call("/api/fabric/grant", {"project_id": project, "commit": commit}))

    def holds(self, project: str, commit: str) -> list[str]:
        return list(self._call(f"/api/fabric/commits/{commit}", method="GET", params={"project_id": project})["objects"])

    def revoke(self, name: str) -> None:
        self._call(f"/api/fabric/members/{name}", method="DELETE")


def join_registry(url: str, name: str, listen: str, copies: int = 2, token: str | None = None) -> dict[str, Any]:
    if load() is not None:
        raise DriverError("validation", "this computer is in a group already: av driver fabric leave first")
    authority = storage.fabric_authority()
    key, public = authority.new_node_key()
    found = RegistryAuthority(url, token).join(name, listen, public)
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_node(key, found["certificate"])
    state = {"role": "registry", "name": name, "listen": listen, "copies": copies, "registry": url,
             "authority": found["authority"], "grant_key": found["grant_key"], "members": _by_name(found["members"])}
    save(state)
    return state


def _by_name(members: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(m["name"]): {"address": str(m["address"]), "fingerprint": str(m["fingerprint"]), "revoked": bool(m["revoked"]),
                             "silent": int(m["silent_seconds"])} for m in members}


def remember(members: list[dict[str, Any]]) -> None:
    with changing() as state:
        state["members"] = _by_name(members)


def members(state: dict[str, Any], clock: Callable[[], float] = time.time) -> list[dict[str, Any]]:
    """Every node as this one knows it, with its health."""
    if state["role"] == "owner":
        listed = member_list(state, clock)
    else:
        listed = [{"name": n, "address": m["address"], "fingerprint": m["fingerprint"], "revoked": m["revoked"],
                   "silent_seconds": m.get("silent", 0)} for n, m in state["members"].items()]
    return [{**m, "state": "revoked" if m["revoked"] else rules.member_state(m["silent_seconds"])} for m in listed]

"""Asking the homes of an object before the registry, and giving them what was fetched."""
from __future__ import annotations

import hashlib
import os
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from av_driver.core import safemode
from av_driver.core import state as state_mod
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.fabric import group
from av_driver.peer import client as peer_client
from av_driver.peer import identity, source, wire
from av_driver.rules import fabric as rules
from av_sdk import storage

GRANT_MARGIN = 60


class OwnerLink:
    """The owner of a Lite group, asked over TLS."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        owner = next((m for m in state["members"].values() if m["fingerprint"] == state.get("owner")), None)
        self.address = owner["address"] if owner else state["owner_address"]

    def _ask(self, request: dict[str, Any], body: bool = False) -> Any:
        try:
            with peer_client.Connection(self.address, group.node_identity(), self.state["authority"], 2.0) as link:
                if link.fingerprint() != self.state["owner"]:
                    raise DriverError("integrity_failed", "the computer at the owner's address is another one")
                link.socket.settimeout(peer_client.TRANSFER_SECONDS)
                answer = link.call(request)
                if not answer.get("found"):
                    raise DriverError("access_denied", "the group's owner refused")
                return b"".join(wire.blocks(link.stream, 1 << 27)) if body else answer
        except (OSError, ssl.SSLError) as exc:
            raise DriverError("unavailable_offline", f"the group's owner cannot be reached: {exc}") from exc

    def heartbeat(self, name: str, address: str) -> list[dict[str, Any]]:
        return list(self._ask({"op": "heartbeat", "address": address})["members"])

    def grant(self, project: str, commit: str) -> dict[str, Any]:
        return dict(self._ask({"op": "grant", "project": project, "commit": commit})["grant"])

    def holds(self, project: str, commit: str) -> list[str]:
        listed: bytes = self._ask({"op": "holds", "project": project, "commit": commit}, body=True)
        return listed.decode().split()


def authority(state: dict[str, Any]) -> Any:
    if state["role"] == "registry":
        return group.RegistryAuthority(state["registry"])
    return group.OwnerAuthority() if state["role"] == "owner" else OwnerLink(state)


def join(token: str, name: str, listen: str) -> dict[str, Any]:
    """Uses an owner's token. The owner's certificate must be the one the token names."""
    if group.load() is not None:
        raise DriverError("validation", "this computer is in a group already: av driver fabric leave first")
    offer = group.read_token(token)
    keys = storage.fabric_authority()
    key, public = keys.new_node_key()
    try:
        with peer_client.Connection(offer["address"], None, None, 5.0) as link:
            if link.fingerprint() != offer["fingerprint"]:
                raise DriverError("integrity_failed", "the computer at that address is not the one that made the token")
            link.socket.settimeout(peer_client.TRANSFER_SECONDS)
            answer = link.call({"op": "join", "secret": offer["secret"], "name": name, "address": listen, "public": public})
    except (OSError, ssl.SSLError) as exc:
        raise DriverError("unavailable_offline", f"cannot reach {offer['address']}: {exc}") from exc
    if not answer.get("found"):
        raise DriverError("access_denied", "the token was refused: it works once, for ten minutes")
    group.folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    group._write_node(key, str(answer["certificate"]))
    state = {"role": "member", "name": str(answer["name"]), "listen": listen, "copies": int(answer["copies"]),
             "owner": offer["fingerprint"], "owner_address": offer["address"], "authority": str(answer["authority"]),
             "grant_key": str(answer["grant_key"]), "members": group._by_name(answer["members"])}
    group.save(state)
    return state


def heartbeat() -> None:
    state = group.load()
    if state is None:
        return
    if state["role"] == "owner":
        with group.changing() as held:
            group.member_list(held)  # drops nodes that have been gone too long
        return
    group.remember(authority(state).heartbeat(state["name"], state["listen"]))


def score(name: str, digest: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{name}|{digest}".encode()).digest()[:8], "big")


def homes(state: dict[str, Any], digest: str, extra: int = 0) -> list[dict[str, Any]]:
    """The nodes this object lives on, best first. Suspect and revoked nodes are not asked."""
    alive = {m["name"]: m for m in group.members(state) if m["state"] == rules.ALIVE}
    ranked = rules.owners({name: score(name, digest) for name in alive}, int(state["copies"]) + extra)
    return [alive[name] for name in ranked if name != state["name"]]


class Grants:
    """One signed grant per project and commit, renewed shortly before it ends."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock, self._lock = clock, threading.Lock()
        self._held: dict[tuple[str, str], dict[str, Any]] = {}

    def get(self, state: dict[str, Any], project: str, commit: str) -> dict[str, Any] | None:
        with self._lock:
            found: dict[str, Any] | None = self._held.get((project, commit))
            if found is not None and found["expires"] - GRANT_MARGIN > self._clock():
                return found
            try:
                found = authority(state).grant(project, commit)
            except (DriverError, storage.StorageError):
                return None
            self._held[(project, commit)] = found
            return found


_grants = Grants()


class Nodes(peer_client.Neighbours):
    """The homes of each object, for one commit."""

    answer_seconds = 2.0  # a node may have to ask the authority what the commit holds

    def __init__(self, project: str, commit: str, grants: Grants | None = None) -> None:
        super().__init__()
        self.project, self.commit, self.grants = project, commit, grants or _grants
        self._digest = ""

    def peers(self) -> list[dict[str, Any]]:
        state = group.load()
        return [] if state is None else homes(state, self._digest, 1)

    def trust(self, peer: dict[str, Any]) -> tuple[identity.Identity, str]:
        state = group.load()
        assert state is not None
        return group.node_identity(), state["authority"]

    def request(self, project_id: str, digest: str) -> dict[str, Any] | None:
        state = group.load()
        grant = None if state is None else self.grants.get(state, self.project, self.commit)
        self._digest = digest
        return None if grant is None else {"op": "object", "digest": digest, "grant": grant}


def give(digest: str, path: Path, grant: dict[str, Any], reason: str = "home") -> int:
    """Offers the object to its homes (`hot`: to one node more than usual). Returns how many took it."""
    state = group.load()
    if state is None:
        return 0
    took = 0
    for node in homes(state, digest, 1 if reason == "hot" else 0):
        try:
            with peer_client.Connection(node["address"], group.node_identity(), state["authority"]) as link:
                link.socket.settimeout(peer_client.TRANSFER_SECONDS)
                with open(path, "rb") as handle:
                    wire.send(link.stream, {"op": "put", "digest": digest, "grant": grant},
                              iter(lambda: handle.read(wire.BLOCK), b""))
                took += bool(wire.receive(link.stream).get("found"))
        except (OSError, ssl.SSLError, DriverError):
            continue
    return took


def replicate_later(digest: str, grant: dict[str, Any], reason: str) -> threading.Thread:
    def run() -> None:
        path = own_copy(digest)
        if path is not None:
            give(digest, path, grant, reason)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def own_copy(digest: str) -> Path | None:
    """What this node itself keeps for the group. The cache only ever holds verified objects."""
    path = driver_home() / "cache" / "objects" / digest[:2] / digest[2:]
    return path if path.is_file() else None


class Shared(source.Neighbourly):
    """`inner` with the group in front. What had to come from `inner` is handed to its homes."""

    def __init__(self, inner: storage.ObjectSource, project: str, commit: str, nodes: Nodes | None = None) -> None:
        super().__init__(inner, project, nodes or Nodes(project, commit))
        self.commit = commit
        self.giving: list[threading.Thread] = []

    def read(self, digest: str, start: int = 0, end: int | None = None,
             cancel: storage.CancelToken | None = None) -> Iterator[bytes]:
        kept_here = None if self._here(digest) else own_copy(digest)
        if kept_here is not None:  # this node is one of the object's homes
            yield from source.pieces(kept_here, start, end)
            return
        part = None if self._here(digest) else self.neighbours.fetch(self.project_id, digest, source.scratch())
        if part is not None:
            try:
                yield from source.pieces(part, start, end)
            finally:
                part.unlink(missing_ok=True)
            return
        if start or end is not None:
            yield from self.inner.read(digest, start, end, cancel)
            return
        source.scratch().mkdir(parents=True, exist_ok=True)
        kept = source.scratch() / f"give-{digest}-{os.getpid()}-{threading.get_ident()}"
        whole = False
        try:
            with open(kept, "wb") as out:
                for block in self.inner.read(digest, cancel=cancel):
                    out.write(block)
                    yield block
            whole = True
        finally:
            if whole and storage.verify_file(kept, digest):
                self._give(digest, kept)
            else:
                kept.unlink(missing_ok=True)

    def _give(self, digest: str, kept: Path) -> None:
        state = group.load()
        grant = None if state is None else self.neighbours.grants.get(state, self.project_id, self.commit)  # type: ignore[attr-defined]
        if grant is None:
            kept.unlink(missing_ok=True)
            return

        def run() -> None:
            try:
                give(digest, kept, grant)
            finally:
                kept.unlink(missing_ok=True)

        thread = threading.Thread(target=run, daemon=True)
        self.giving.append(thread)
        thread.start()


def around(objects: storage.ObjectSource, project: str, commit: str) -> storage.ObjectSource:
    """`objects` with the group in front, when the fabric module is on and this computer is in a group."""
    current = state_mod.load()
    if "fabric" not in current["modules"] or not state_mod.may_start(current) or not safemode.allows("fabric") or group.load() is None:
        return objects
    return Shared(objects, project, commit)

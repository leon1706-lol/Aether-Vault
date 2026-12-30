"""Asking neighbours for a piece before the registry. Whatever arrives is verified before anyone sees it, so a neighbour
can only be slow, never wrong."""
from __future__ import annotations

import logging
import os
import socket
import ssl
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, cast

from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.peer import identity as identity_mod
from av_driver.peer import store, wire
from av_sdk import storage

log = logging.getLogger(__name__)
ASK_SECONDS = 0.15  # a neighbour that has not answered by then is not waited for: the registry is asked instead
TRANSFER_SECONDS = 30.0
REST_AFTER, REST_SECONDS = 2, 300.0
PIECE_LIMIT = 1 << 40


def my_identity() -> identity_mod.Identity:
    mine = identity_mod.make(driver_home() / "peer")
    if identity_mod.shared_name(mine.cert) and all(p.get("revoked") for p in store.load()["peers"].values()):
        mine.cert.unlink()  # nothing is paired with it, so nothing breaks
        mine = identity_mod.make(driver_home() / "peer")
    return mine


def split_address(address: str) -> tuple[str, int]:
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise DriverError("validation", f"'{address}' is not ADDRESS:PORT")
    return host.strip("[]"), int(port)


class Connection:
    def __init__(self, address: str, identity: identity_mod.Identity | None, trusted: str | None,
                 connect_seconds: float = ASK_SECONDS) -> None:
        host, port = split_address(address)
        identity_mod.check_address(host)
        raw = socket.create_connection((host, port), timeout=connect_seconds)
        try:
            context = identity_mod.client_context(identity, trusted)
            self.socket = context.wrap_socket(raw, server_hostname=identity_mod.SERVER_NAME)
        except BaseException:
            raw.close()
            raise
        self.stream = cast("IO[bytes]", self.socket.makefile("rwb"))

    def fingerprint(self) -> str:
        shown = self.socket.getpeercert(binary_form=True)
        return identity_mod.fingerprint_of(shown or b"")

    def call(self, request: dict[str, Any]) -> dict[str, Any]:
        wire.send(self.stream, request)
        return wire.receive(self.stream)

    def close(self) -> None:
        try:
            self.stream.close()
        except OSError:  # pragma: no cover - only when the other side vanished with bytes unsent
            pass
        self.socket.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def pair(code: str, name: str, listen: str = "", connect_seconds: float = 5.0, at: str = "") -> dict[str, str]:
    """Uses another computer's code. Its certificate must be the one the code names, or nothing is sent."""
    offer = store.read_code(code)
    if at:  # a forwarded port: the certificate still has to be the one the code names
        offer["address"] = at
    identity = my_identity()
    try:
        with Connection(offer["address"], None, None, connect_seconds) as link:
            if link.fingerprint() != offer["fingerprint"]:
                raise DriverError("integrity_failed", "the computer at that address is not the one that made the code")
            link.socket.settimeout(TRANSFER_SECONDS)
            answer = link.call({"op": "pair", "secret": offer["secret"], "name": name, "cert": identity.cert.read_text(),
                                "address": listen})
    except (OSError, ssl.SSLError) as exc:
        raise DriverError("unavailable_offline", f"cannot reach {offer['address']}: {exc}") from exc
    cert = str(answer.get("cert", ""))
    if not answer.get("found") or identity_mod.pem_fingerprint(cert) != offer["fingerprint"]:
        raise DriverError("access_denied", "the code was refused: it works once, for ten minutes")
    chosen = store.add_peer(str(answer.get("name", "")), cert, offer["fingerprint"], offer["address"])
    return {"name": chosen, "fingerprint": offer["fingerprint"], "address": offer["address"]}


class Neighbours:
    """The paired computers that can be asked. One that fails twice is left alone for five minutes."""

    connect_seconds = ASK_SECONDS  # for the connection and its TLS handshake
    answer_seconds = ASK_SECONDS  # how long an answer is waited for once connected

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def peers(self) -> list[dict[str, Any]]:
        return [{"name": name, **peer} for name, peer in store.load()["peers"].items()
                if not peer.get("revoked") and peer.get("address")]

    def trust(self, peer: dict[str, Any]) -> tuple[identity_mod.Identity, str]:
        """(what this computer shows, what it accepts from that neighbour)."""
        return my_identity(), peer["cert"]

    def request(self, project_id: str, digest: str) -> dict[str, Any] | None:
        return {"op": "object", "project": project_id, "digest": digest}

    def reachable(self) -> list[dict[str, Any]]:
        now = self._clock()
        with self._lock:
            resting = {name for name, (count, until) in self._failures.items() if count >= REST_AFTER and until > now}
        return [peer for peer in self.peers() if peer["name"] not in resting]

    def _note(self, name: str, failed: bool) -> None:
        with self._lock:
            if not failed:
                self._failures.pop(name, None)
                return
            count, until = self._failures.get(name, (0, 0.0))
            if count >= REST_AFTER and until <= self._clock():
                count = 0
            self._failures[name] = (count + 1, self._clock() + REST_SECONDS)

    def fetch(self, project_id: str, digest: str, folder: Path) -> Path | None:
        """A verified file holding the object, from the first neighbour that has it; None when none does."""
        request = self.request(project_id, digest)
        if request is None:
            return None
        for peer in self.reachable():
            part = None
            try:
                with Connection(peer["address"], *self.trust(peer), connect_seconds=self.connect_seconds) as link:
                    link.socket.settimeout(self.answer_seconds)
                    answer = link.call(request)
                    if not answer.get("found"):
                        self._note(peer["name"], False)
                        continue
                    link.socket.settimeout(TRANSFER_SECONDS)
                    folder.mkdir(parents=True, exist_ok=True)
                    handle, name = tempfile.mkstemp(prefix="peer-", suffix=".part", dir=folder)
                    part = Path(name)
                    with os.fdopen(handle, "wb") as out:
                        for block in wire.blocks(link.stream, PIECE_LIMIT):
                            out.write(block)
                if not storage.verify_file(part, digest):
                    raise DriverError("integrity_failed", "the neighbour sent other bytes")
                self._note(peer["name"], False)
                return part
            except (OSError, ssl.SSLError, DriverError) as error:
                log.warning("neighbour %s did not serve %s: %s", peer["name"], digest[:12], error)
                self._note(peer["name"], True)
                if part is not None:
                    part.unlink(missing_ok=True)
        return None

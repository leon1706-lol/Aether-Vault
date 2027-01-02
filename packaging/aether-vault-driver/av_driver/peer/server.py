"""Answers peers over mutual TLS. Two kinds of neighbour:

paired   your other PCs: known by their pinned certificate, only shared projects, only objects a commit of them holds.
cluster  the nodes of one cluster: signed by its authority, and each request carries the workload's own registry
         credential, which the registry is asked about.
"Not allowed" and "not here" are the same answer."""
from __future__ import annotations

import socket
import socketserver
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any, cast

from av_driver.errors import DriverError
from av_driver.io.limiter import Limiter
from av_driver.peer import identity as identity_mod
from av_driver.peer import store, wire
from av_driver.rules import peer as rules
from av_sdk import storage

CONNECTIONS, TIMEOUT, WANTED = 8, 30.0, 1000
PUT_LIMIT = 1 << 34  # the largest copy a node takes
MISSING: tuple[dict[str, Any], None] = ({"found": False}, None)
Answer = tuple[dict[str, Any], "Iterator[bytes] | None"]


def _digest_text(value: object) -> str:
    text = str(value)
    if len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
        raise DriverError("validation", "not a digest")
    return text


class Service:
    def handle(self, shown: bytes | None, request: dict[str, Any]) -> Answer:
        raise DriverError("validation", "this service has no handle")

    def trusted(self) -> str:
        raise DriverError("validation", "this service has no trusted")


class Paired(Service):
    def __init__(self, identity: identity_mod.Identity, name: str, clock: Callable[[], float] = time.time) -> None:
        self.identity, self.name, self._clock = identity, name, clock
        self._holds: dict[str, tuple[float, frozenset[str]]] = {}

    def trusted(self) -> str:
        return "".join(p["cert"] for p in store.load()["peers"].values() if not p.get("revoked"))

    def _in_project(self, root: str, digest: str) -> bool:
        found = self._holds.get(root)
        age = None if found is None else self._clock() - found[0]
        # a new commit shows within two seconds, and asking for unknown objects cannot make this computer rescan all the time
        if found is None or age is None or age > 30 or (digest not in found[1] and age > 2):
            try:
                found = (self._clock(), storage.open_repository(root).committed_digests())
            except storage.StorageError:
                return False
            self._holds[root] = found
        return digest in found[1]

    def handle(self, shown: bytes | None, request: dict[str, Any]) -> Answer:
        operation = request.get("op")
        if operation == "pair":
            return self._pair(request)
        data = store.load()
        fingerprint = identity_mod.fingerprint_of(shown) if shown else None
        known = next((p for p in data["peers"].values() if p["fingerprint"] == fingerprint), None)
        if operation == "ping":
            return {"found": known is not None and not known.get("revoked")}, None
        if operation not in ("have", "object"):
            return MISSING
        root = data["shares"].get(str(request.get("project")))

        def may(digest: str) -> storage.ObjectSource | None:
            paired, revoked = known is not None, bool(known and known.get("revoked"))
            inside = root is not None and self._in_project(root, digest)
            if not rules.may_answer(paired, revoked, root is not None, inside):
                return None
            objects = storage.open_repository(str(root)).objects
            return objects if objects.has(digest) else None

        if operation == "have":
            wanted = [_digest_text(d) for d in list(request.get("digests") or [])[:WANTED]]
            return {"found": True, "digests": [d for d in wanted if may(d) is not None]}, None
        digest = _digest_text(request.get("digest"))
        source = may(digest)
        return MISSING if source is None else ({"found": True, "body": True}, source.read(digest))

    def _pair(self, request: dict[str, Any]) -> Answer:
        cert = str(request.get("cert", ""))
        fingerprint = identity_mod.pem_fingerprint(cert)
        if not store.use_code(str(request.get("secret", ""))):
            return MISSING
        store.add_peer(str(request.get("name", "")), cert, fingerprint, str(request.get("address", "")))
        return {"found": True, "name": self.name, "cert": self.identity.cert.read_text()}, None


class Cluster(Service):
    """`may(credential, commit, digest)` asks the registry whether the workload itself could read the object."""

    def __init__(self, authority: str, lookup: Callable[[str], Path | None], may: Callable[[str, str, str], bool]) -> None:
        self.authority, self._lookup, self._may = authority, lookup, may

    def trusted(self) -> str:
        return self.authority

    def handle(self, shown: bytes | None, request: dict[str, Any]) -> Answer:
        if shown is None:
            return MISSING
        if request.get("op") == "ping":
            return {"found": True}, None
        if request.get("op") != "object":
            return MISSING
        digest = _digest_text(request.get("digest"))
        path = self._lookup(digest)
        credential, commit = str(request.get("credential", "")), _digest_text(request.get("commit"))
        if path is None or not credential or not self._may(credential, commit, digest):
            return MISSING
        return {"found": True, "body": True}, _file_blocks(path)


def _file_blocks(path: Path) -> Iterator[bytes]:
    with open(path, "rb") as handle:
        while block := handle.read(wire.BLOCK):
            yield block


class PeerServer:
    def __init__(self, identity: identity_mod.Identity, service: Service, host: str, port: int = 0,
                 bytes_per_second: int | None = None, paused: Callable[[], bool] = lambda: False) -> None:
        identity_mod.check_address(host)
        self.identity, self.service, self.paused = identity, service, paused
        slots = threading.BoundedSemaphore(CONNECTIONS)
        limiter = Limiter(bytes_per_second) if bytes_per_second else None
        outer = self

        def paced(blocks: Iterator[bytes]) -> Iterator[bytes]:
            for block in blocks:
                if limiter is not None:
                    limiter.acquire(len(block))
                yield block

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                if outer.paused() or not slots.acquire(blocking=False):
                    return
                try:
                    self.request.settimeout(TIMEOUT)
                    context = identity_mod.server_context(outer.identity, outer.service.trusted())
                    with context.wrap_socket(self.request, server_side=True) as secure:
                        stream = cast("IO[bytes]", secure.makefile("rwb"))
                        shown = secure.getpeercert(binary_form=True)
                        while True:
                            request = wire.receive(stream)
                            if shown is None:  # a stranger: one answer (pairing needs no more), and nothing else is read
                                try:
                                    answer, blocks = outer.service.handle(None, request)
                                except (DriverError, storage.StorageError):
                                    answer, blocks = MISSING
                                wire.send(stream, answer, None if blocks is None else paced(blocks))
                                break
                            if request.get("op") == "put" and hasattr(outer.service, "receive"):
                                incoming = wire.blocks(stream, PUT_LIMIT)
                                answer, blocks = outer.service.receive(shown, request, incoming)
                                for _ in incoming:  # what was not wanted is read past
                                    pass
                            else:
                                try:
                                    answer, blocks = outer.service.handle(shown, request)
                                except (DriverError, storage.StorageError):
                                    answer, blocks = MISSING  # "not allowed" looks like "not here"
                            wire.send(stream, answer, None if blocks is None else paced(blocks))
                except (OSError, ssl.SSLError, DriverError, storage.StorageError, ValueError, TypeError, KeyError):
                    pass  # a hostile or broken peer only loses its own connection
                finally:
                    slots.release()

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True
            address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

        try:
            self._server = Server((host, port), Handler)
        except OSError as exc:
            raise DriverError("validation", f"cannot listen on {host}:{port}: {exc}") from exc
        self.address = f"{host}:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="av-peer")

    def start(self) -> None:
        self.paused()  # on Windows the first answer takes a second: asked now, not while a neighbour waits
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class Hosting:
    """What runs a listener for this computer: `tick` starts it, `stop` ends it."""

    server: PeerServer | None = None
    address = ""

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.address = ""

"""What a node answers, and the listener with its heartbeat inside the runtime."""
from __future__ import annotations

import shutil
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from av_driver.core import safemode
from av_driver.core import state as state_mod
from av_driver.errors import DriverError
from av_driver.fabric import client, group
from av_driver.peer import client as peer_client
from av_driver.peer import identity, server, store
from av_driver.peer import host as peer_host
from av_driver.rules import fabric as rules
from av_sdk import storage

HOT_AFTER, HOT_SECONDS = 5, 600.0
SCOPE = "fabric"


class FabricService(server.Service):
    """`join`, `heartbeat`, `grant` and `holds` are the owner's; `object` and `put` are every node's and need a grant."""

    def __init__(self, clock: Callable[[], float] = time.time, replicate: Callable[[str, dict[str, Any], str], object] | None = None,
                 public_key: str | None = None) -> None:
        self._clock = clock
        self.owner = group.OwnerAuthority(clock)
        self._holds: OrderedDict[tuple[str, str], frozenset[str]] = OrderedDict()
        self._served: dict[str, list[float]] = {}
        self._replicate = replicate

    def trusted(self) -> str:
        state = group.load()
        return str(state["authority"]) if state else ""

    def _member(self, state: dict[str, Any], shown: bytes | None) -> dict[str, Any] | None:
        if shown is None:
            return None
        fingerprint = identity.fingerprint_of(shown)
        found = next(((n, m) for n, m in state["members"].items() if m["fingerprint"] == fingerprint), None)
        return None if found is None or found[1]["revoked"] else {"name": found[0], **found[1]}

    def _commit_holds(self, state: dict[str, Any], project: str, commit: str) -> frozenset[str]:
        key = (project, commit)
        if key not in self._holds:
            self._holds[key] = frozenset(client.authority(state).holds(project, commit))
            while len(self._holds) > 32:
                self._holds.popitem(last=False)
        return self._holds[key]

    def _granted(self, state: dict[str, Any], grant: object, digest: str) -> bool:
        if not isinstance(grant, dict) or not storage.fabric_authority().grant_is_signed(state["grant_key"], grant):
            return False
        holds = digest in self._commit_holds(state, grant["project"], grant["commit"])
        return rules.may_serve(True, int(self._clock()), grant["issued"], grant["expires"], True, holds)

    def handle(self, shown: bytes | None, request: dict[str, Any]) -> server.Answer:
        state, operation = group.load(), request.get("op")
        if state is None:
            return server.MISSING
        if operation == "join" and state["role"] == "owner":
            answer = self.owner.join(str(request.get("secret", "")), str(request.get("name", "")),
                                     str(request.get("address", "")), str(request.get("public", "")))
            return {"found": True, **answer}, None
        member = self._member(state, shown)
        if member is None:
            return server.MISSING
        if state["role"] == "owner" and operation in ("heartbeat", "grant", "holds"):
            if operation == "heartbeat":
                listed = self.owner.heartbeat(member["fingerprint"], str(request.get("address", "")))
                return {"found": True, "members": listed}, None
            project, commit = str(request.get("project")), server._digest_text(request.get("commit"))
            if operation == "grant":
                return {"found": True, "grant": self.owner.grant(project, commit)}, None
            listed_objects = "\n".join(self.owner.holds(project, commit)).encode()
            return {"found": True, "body": True}, iter([listed_objects])
        if operation == "object":
            digest = server._digest_text(request.get("digest"))
            path = self._have(digest)
            if path is None or not self._granted(state, request.get("grant"), digest):
                return server.MISSING
            self._popular(digest, request["grant"])
            return {"found": True, "body": True}, server._file_blocks(path)
        return server.MISSING

    def _have(self, digest: str) -> Path | None:
        found = client.own_copy(digest)
        if found is not None:
            return found
        for root in store.load()["shares"].values():
            try:
                path = storage.open_repository(root).objects.raw_path_or_none(digest)  # type: ignore[attr-defined]
            except storage.StorageError:
                continue
            if path is not None:
                return Path(path)
        return None

    def _popular(self, digest: str, grant: dict[str, Any]) -> None:
        """An object asked for often gets one more copy."""
        now = self._clock()
        served = [t for t in self._served.get(digest, []) if now - t < HOT_SECONDS] + [now]
        self._served[digest] = served
        if len(served) == HOT_AFTER and self._replicate is not None:
            self._replicate(digest, grant, "hot")

    def receive(self, shown: bytes | None, request: dict[str, Any], blocks: Iterator[bytes]) -> server.Answer:
        """A copy another node offers. Kept only with a valid grant for it, and only if it is what it claims to be."""
        state = group.load()
        digest = server._digest_text(request.get("digest"))
        if state is None or self._member(state, shown) is None or not self._granted(state, request.get("grant"), digest):
            return server.MISSING
        keep_copy(digest, blocks)
        return {"found": True}, None


def keep_copy(digest: str, blocks: Iterator[bytes]) -> None:
    from av_driver import api

    cache = api.open_cache()
    try:
        cache.partial_dir().mkdir(parents=True, exist_ok=True)
        part = cache.partial_dir() / f"fabric-{digest}-{threading.get_ident()}"
        try:
            with open(part, "wb") as out:
                for block in blocks:
                    # the size is unknown until the last block: a sender must not fill the disk past the user's floor
                    if shutil.disk_usage(part.parent).free - len(block) < cache.min_free:
                        raise DriverError("disk_full", "no room for another node's copy")
                    out.write(block)
            if not storage.verify_file(part, digest):
                raise DriverError("integrity_failed", "another node sent other bytes")
            cache.adopt(part, digest, SCOPE, move=True)
        finally:
            part.unlink(missing_ok=True)
    finally:
        cache.close()


class Host:
    """Listens and reports while this computer is in a group and the module is on."""

    def __init__(self) -> None:
        self.server: server.PeerServer | None = None
        self.address = ""
        self.problem = ""
        self._beat = 0.0

    def wanted(self) -> str | None:
        current = state_mod.load()
        if "fabric" not in current["modules"] or not state_mod.may_start(current) or not safemode.allows("fabric"):
            return None
        joined = group.load()
        return joined["listen"] if joined else None

    def tick(self, now: float | None = None) -> bool:
        address = self.wanted()
        if address != self.address:
            self.stop()
            self.address = address or ""
            if address:
                try:
                    host, port = peer_client.split_address(address)
                    self.server = server.PeerServer(group.node_identity(), FabricService(replicate=client.replicate_later), host,
                                                    port, paused=lambda: peer_host.paused_for(address))
                    self.server.start()
                    self.problem = ""
                except (DriverError, OSError) as error:
                    self.problem = str(error)
                    print(f"fabric: {error}", file=sys.stderr)
        now = time.monotonic() if now is None else now
        if self.address and now - self._beat >= group.HEARTBEAT_SECONDS:
            self._beat = now
            threading.Thread(target=self.beat, daemon=True).start()
        return self.server is not None

    def beat(self) -> None:
        try:
            client.heartbeat()
            self.problem = ""
        except (DriverError, storage.StorageError, OSError) as error:
            self.problem = str(error)

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.address = ""

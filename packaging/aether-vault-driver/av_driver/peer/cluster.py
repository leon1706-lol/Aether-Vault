"""The nodes of a Kubernetes cluster as neighbours. They are found through a headless Service, know each other by a
certificate of the cluster's authority, and answer a request only if the registry would let that workload read it."""
from __future__ import annotations

import os
import socket
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from av_driver.core import safemode
from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.peer import client, identity, server, source
from av_sdk import storage

SERVICE, PORT, AUTHORITY, POD_IP = "AV_PEER_CLUSTER", "AV_PEER_PORT", "AV_PEER_CA_DIR", "AV_POD_IP"
DEFAULT_PORT = 7461


def node_identity(env: Mapping[str, str] = os.environ) -> tuple[identity.Identity, str]:
    """This node's certificate, signed by the authority mounted at AV_PEER_CA_DIR (`tls.crt`, `tls.key`), and the
    authority's certificate."""
    folder = Path(env[AUTHORITY])
    authority = (folder / "tls.crt", folder / "tls.key")
    if not all(part.is_file() for part in authority):
        raise DriverError("validation", f"the peer authority is missing in {folder}")
    return identity.make(driver_home() / "peer" / "node", authority), authority[0].read_text(encoding="utf-8")


class Nodes(client.Neighbours):
    """The other node plugins, asked with this workload's own credential for this commit."""

    connect_seconds = 1.0  # a handshake between busy nodes takes longer than on a home network
    answer_seconds = 2.0  # the neighbour asks the registry before it answers

    def __init__(self, service: str, port: int, credential: Callable[[], str | None], commit: str,
                 env: Mapping[str, str] = os.environ, resolve: Callable[..., Any] = socket.getaddrinfo) -> None:
        super().__init__()
        self.service, self.port, self.credential, self.commit, self.env, self._resolve = service, port, credential, commit, env, resolve
        self._mine: tuple[identity.Identity, str] | None = None

    def peers(self) -> list[dict[str, Any]]:
        try:
            found = self._resolve(self.service, self.port, type=socket.SOCK_STREAM)
        except OSError:
            return []
        own = self.env.get(POD_IP, "")
        addresses = sorted({str(entry[4][0]) for entry in found} - {own})
        return [{"name": a, "address": f"[{a}]:{self.port}" if ":" in a else f"{a}:{self.port}"} for a in addresses]

    def trust(self, peer: dict[str, Any]) -> tuple[identity.Identity, str]:
        if self._mine is None:
            self._mine = node_identity(self.env)
        return self._mine

    def request(self, project_id: str, digest: str) -> dict[str, Any] | None:
        credential = self.credential()
        return None if not credential else {"op": "object", "digest": digest, "commit": self.commit, "credential": credential}


def around(objects: storage.ObjectSource, repository: object, commit: str,
           env: Mapping[str, str] = os.environ) -> storage.ObjectSource:
    """`objects` with the other nodes in front, when this runs in a cluster for a workload."""
    if not env.get(SERVICE) or not isinstance(repository, storage.RemoteRepository) or repository.workload_credential() is None \
            or not safemode.allows("peer"):
        return objects
    nodes = Nodes(env[SERVICE], int(env.get(PORT) or DEFAULT_PORT), repository.workload_credential, commit, env)
    return source.Neighbourly(objects, repository.project_id, nodes)


def cached(digest: str) -> Path | None:
    """The verified copy in this node's cache, if it has one."""
    path = driver_home() / "cache" / "objects" / digest[:2] / digest[2:]  # the cache only ever holds verified objects
    return path if path.is_file() else None


def serve(registry: str, env: Mapping[str, str] = os.environ, lookup: Callable[[str], Path | None] = cached) -> server.PeerServer:
    """This node's side, listening on the pod's own address."""
    mine, authority = node_identity(env)
    service = server.Cluster(authority, lookup,
                             lambda credential, commit, digest: storage.workload_may_read(registry, credential, commit, digest))
    served = server.PeerServer(mine, service, env[POD_IP], int(env.get(PORT) or DEFAULT_PORT))
    served.start()
    return served

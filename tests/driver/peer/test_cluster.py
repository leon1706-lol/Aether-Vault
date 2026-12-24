"""Cluster nodes as neighbours: found by name, trusted by the cluster's authority, answering only for workloads."""
from __future__ import annotations

import hashlib
import socket

import pytest

from av_driver.core.files import driver_home
from av_driver.errors import DriverError
from av_driver.peer import cluster, identity, source
from av_sdk import storage

HOST = "127.0.0.1"


def _env(tmp_path, port: int) -> dict[str, str]:
    cert, key = identity.make_authority(tmp_path / "ca")
    folder = tmp_path / "secret"
    folder.mkdir()
    (folder / "tls.crt").write_bytes(cert.read_bytes())
    (folder / "tls.key").write_bytes(key.read_bytes())
    return {cluster.SERVICE: "nodes.test", cluster.PORT: str(port), cluster.AUTHORITY: str(folder), cluster.POD_IP: HOST}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


def test_a_neighbour_node_serves_a_cached_piece_to_an_allowed_workload(tmp_path, monkeypatch):
    env = _env(tmp_path, _free_port())
    data = b"cached on the other node"
    digest = hashlib.sha256(data).hexdigest()
    assert cluster.cached(digest) is None
    held = driver_home() / "cache" / "objects" / digest[:2] / digest[2:]
    held.parent.mkdir(parents=True)
    held.write_bytes(data)
    monkeypatch.setattr(storage, "workload_may_read", lambda url, credential, commit, found: (url, credential) == ("https://reg", "avw_ok"))
    served = cluster.serve("https://reg", env)
    try:
        port = int(env[cluster.PORT])
        found = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (HOST, port))]
        other = {**env, cluster.POD_IP: "10.9.9.9"}  # the asking node is another pod
        credential = ["avw_ok"]
        nodes = cluster.Nodes("nodes.test", port, lambda: credential[0], "c" * 64, other, resolve=lambda *a, **k: found)
        assert nodes.fetch("p", digest, tmp_path / "in").read_bytes() == data
        credential[0] = "avw_other"
        assert nodes.fetch("p", digest, tmp_path / "in") is None
        credential[0] = None
        assert nodes.fetch("p", digest, tmp_path / "in") is None
        itself = cluster.Nodes("nodes.test", port, lambda: "avw_ok", "c" * 64, env, resolve=lambda *a, **k: found)
        assert itself.peers() == []

        def unknown(*args, **kwargs):
            raise OSError("no such name")

        assert cluster.Nodes("nodes.test", port, lambda: "avw_ok", "c" * 64, env, resolve=unknown).peers() == []
        six = cluster.Nodes("n", port, lambda: None, "c" * 64, env, resolve=lambda *a, **k: [(0, 0, 0, "", ("fd00::2", port))])
        assert six.peers()[0]["address"] == f"[fd00::2]:{port}"
    finally:
        served.stop()


def test_only_a_workload_in_a_cluster_asks_the_nodes(tmp_path):
    class Held:
        def workload_credential(self):
            return "avw_x"

    local = object()
    assert cluster.around(local, Held(), "c" * 64, {}) is local
    assert cluster.around(local, Held(), "c" * 64, {cluster.SERVICE: "s"}) is local  # not a registry project

    class Client:
        class session:
            headers = {"Authorization": "Bearer avw_abc"}

    repository = storage.RemoteRepository.__new__(storage.RemoteRepository)
    repository.client, repository._workload, repository.project_id = Client(), True, "p"
    wrapped = cluster.around(local, repository, "c" * 64, {cluster.SERVICE: "s"})
    assert isinstance(wrapped, source.Neighbourly) and wrapped.neighbours.port == cluster.DEFAULT_PORT
    assert repository.workload_credential() == "avw_abc"
    repository._workload = False
    assert cluster.around(local, repository, "c" * 64, {cluster.SERVICE: "s"}) is local


def test_a_missing_authority_is_reported(tmp_path):
    with pytest.raises(DriverError, match="authority is missing"):
        cluster.node_identity({cluster.AUTHORITY: str(tmp_path)})


def test_asking_the_registry_is_a_yes_only_on_a_clear_yes(monkeypatch):
    import requests

    calls = []

    class Answer:
        status_code = 200

    def head(url, **kwargs):
        calls.append((url, kwargs["headers"]))
        return Answer()

    monkeypatch.setattr(requests, "head", head)
    digest, commit = "a" * 64, "b" * 64
    assert storage.workload_may_read("https://reg/", "avw_t", commit, digest)
    assert calls == [(f"https://reg/api/objects/{digest}", {"Authorization": "Bearer avw_t", "X-AV-Commit": commit})]
    Answer.status_code = 403
    assert not storage.workload_may_read("https://reg", "avw_t", commit, digest)
    assert not storage.workload_may_read("https://reg", "a-user-token", commit, digest)
    assert not storage.workload_may_read("http://far.example", "avw_t", commit, digest)  # never over plain HTTP
    assert len(calls) == 2

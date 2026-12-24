"""The cache fabric over real TLS on loopback: three nodes in their own homes, and the registry as authority."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_driver.core import state as state_mod
from av_driver.errors import DriverError
from av_driver.fabric import client, group, service
from av_driver.peer import client as peer_client
from av_driver.peer import store, wire
from av_sdk import storage
from python.av_cli.main import cli

HOST = "127.0.0.1"
SERVE = """
import sys
from av_driver.core import state
from av_driver.fabric import service
state.enable(["fabric"])
host = service.Host()
assert host.tick(now=0.0), host.problem
print("listening", flush=True)
sys.stdin.read()  # until the test closes it: a clean end keeps this process's coverage
host.stop()
"""


def _address() -> str:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return f"{HOST}:{probe.getsockname()[1]}"


class Node:
    """One computer of the group: its own Driver home, switched to while it acts."""

    def __init__(self, tmp_path: Path, name: str, monkeypatch) -> None:
        self.name, self.home, self.address = name, tmp_path / f"home-{name}", _address()
        self.monkeypatch = monkeypatch
        self.process: subprocess.Popen[str] | None = None

    def here(self) -> None:
        self.monkeypatch.setenv("AV_DRIVER_HOME", str(self.home))

    def listen(self) -> None:
        """A process of its own, so that each node has its own home whatever the test is doing meanwhile."""
        self.process = subprocess.Popen([sys.executable, "-c", SERVE], env={**os.environ, "AV_DRIVER_HOME": str(self.home)},
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.process.stdout is not None and self.process.stdout.readline().strip() == "listening"

    def stop(self) -> None:
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(10)
            self.process.stdout.close()
            self.process = None


@pytest.fixture
def vault(repo):
    pytest.importorskip("aether_core")
    (repo / "weights.bin").write_bytes(os.urandom(200_000))
    for args in (["add", "."], ["commit", "-m", "first", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    return repo


@pytest.fixture
def facts(vault):
    repository = storage.open_repository(vault)
    data = (vault / "weights.bin").read_bytes()
    commit = repository.resolve("HEAD").commit
    return repository, repository.project_id, commit, hashlib.sha256(data).hexdigest(), data


@pytest.fixture
def three(tmp_path, vault, facts, monkeypatch):
    nodes = [Node(tmp_path, name, monkeypatch) for name in ("owner", "second", "third")]
    owner = nodes[0]
    owner.here()
    group.create("owner", owner.address, copies=2)
    store.share(facts[1], str(vault))
    owner.listen()
    for node in nodes[1:]:
        owner.here()
        token = group.new_token()
        node.here()
        client.join(token, node.name, node.address)
        node.listen()
    for node in nodes:
        node.here()
        client.heartbeat()
    yield nodes
    for node in nodes:
        node.stop()


def test_tokens_work_once_and_names_stay_apart(tmp_path, monkeypatch):
    owner = Node(tmp_path, "owner", monkeypatch)
    owner.here()
    group.create("node", owner.address)
    owner.listen()
    token = group.new_token()
    other = Node(tmp_path, "other", monkeypatch)
    other.here()
    assert client.join(token, "node", other.address)["name"] == "node-2"
    with pytest.raises(DriverError, match="in a group already"):
        client.join(token, "node", other.address)
    with pytest.raises(DriverError, match="only the computer"):
        group.new_token()
    third = Node(tmp_path, "third", monkeypatch)
    third.here()
    with pytest.raises(DriverError, match="refused"):
        client.join(token, "x", third.address)
    with pytest.raises(DriverError, match="not a fabric token"):
        client.join("avf1_!!", "x", third.address)
    with pytest.raises(DriverError, match="not the one"):
        owner.here()
        wrong = group.read_token(group.new_token())
        third.here()
        import base64

        client.join(group.PREFIX + base64.urlsafe_b64encode(json.dumps(
            {"a": wrong["address"], "f": "0" * 64, "s": wrong["secret"]}).encode()).decode(), "x", third.address)
    with pytest.raises(DriverError, match="in no group"):
        with group.changing():
            pass
    owner.stop()
    with pytest.raises(DriverError, match="cannot reach"):
        client.join(token, "x", third.address)
    with pytest.raises(DriverError, match="1 to 3"):
        group.create("x", third.address, copies=4)


def test_an_object_reaches_its_homes_and_is_served_from_there(three, facts, tmp_path):
    repository, project, commit, digest, data = facts
    owner, second, third = three

    class Registry(storage.ObjectSource):
        asked = 0

        def capabilities(self):
            return storage.Capabilities(range_reads=False, batch_download=False, resume=False, compressed_objects=False, local=False)

        def read(self, wanted, start=0, end=None, cancel=None):
            Registry.asked += 1
            yield data[start:end]

    repository.objects.local_path(digest).rename(tmp_path / "set-aside")  # no node has it yet
    second.here()
    first = client.Shared(Registry(), project, commit)
    assert b"".join(first.read(digest)) == data and Registry.asked == 1
    for thread in first.giving:
        thread.join(10)
    stored = [n for n in three if (n.home / "cache" / "objects" / digest[:2] / digest[2:]).is_file()]
    assert stored, "no home took the copy"
    third.here()
    again = client.Shared(Registry(), project, commit)
    assert b"".join(again.read(digest)) == data and b"".join(again.read(digest, 5, 9)) == data[5:9]
    assert Registry.asked == 1  # the group had it
    assert b"".join(again.read("0" * 64)) == data and Registry.asked == 2  # nobody holds this one
    assert b"".join(again.read("0" * 64, 2, 4)) == data[2:4]


def test_grants_revocation_and_what_is_refused(three, facts, vault):
    repository, project, commit, digest, data = facts
    owner, second, third = three
    owner.here()
    with pytest.raises(DriverError, match="not shared"):
        group.OwnerAuthority().grant("another", commit)
    with pytest.raises(DriverError, match="no such commit"):
        group.OwnerAuthority().grant(project, "a" * 64)
    grant = group.OwnerAuthority().grant(project, commit)
    signer, public = storage.fabric_authority().new_signer()
    forged = storage.fabric_authority().sign_grant(signer, project, commit, grant["issued"])
    third.here()
    state = group.load()
    identity = group.node_identity()

    def ask(node, request):
        with peer_client.Connection(node.address, identity, state["authority"], 2.0) as link:
            link.socket.settimeout(10)
            answer = link.call(request)
            return answer, b"".join(wire.blocks(link.stream, 1 << 30)) if answer.get("body") else b""

    assert ask(owner, {"op": "object", "digest": digest, "grant": grant})[1] == data
    assert not ask(owner, {"op": "object", "digest": digest, "grant": forged})[0]["found"]
    assert not ask(owner, {"op": "object", "digest": digest, "grant": {**grant, "commit": "b" * 64}})[0]["found"]
    assert not ask(owner, {"op": "object", "digest": digest})[0]["found"]
    assert not ask(owner, {"op": "object", "digest": "0" * 64, "grant": grant})[0]["found"]
    assert not ask(owner, {"op": "unknown"})[0]["found"]
    assert not ask(second, {"op": "heartbeat", "address": "x"})[0]["found"]  # only the owner keeps the list
    # a copy nobody may put without a grant, and wrong bytes are not kept
    for request, body in (({"op": "put", "digest": digest, "grant": forged}, data),
                          ({"op": "put", "digest": digest, "grant": grant}, b"other bytes")):
        with peer_client.Connection(second.address, identity, state["authority"], 2.0) as link:
            link.socket.settimeout(10)
            wire.send(link.stream, request, iter([body]))
            try:
                assert not wire.receive(link.stream)["found"]
            except (OSError, DriverError):
                pass
    assert not (second.home / "cache" / "objects" / digest[:2] / digest[2:]).is_file()
    with peer_client.Connection(second.address, None, state["authority"], 2.0) as link:
        assert not link.call({"op": "object", "digest": digest, "grant": grant})["found"]
    owner.here()
    group.OwnerAuthority().revoke("third")
    with pytest.raises(DriverError, match="no other node"):
        group.OwnerAuthority().revoke("owner")
    third.here()
    assert not ask(owner, {"op": "object", "digest": digest, "grant": grant})[0]["found"]
    with pytest.raises(DriverError, match="refused"):
        client.heartbeat()


def test_silent_nodes_are_left_alone_and_then_removed(tmp_path, monkeypatch):
    owner = Node(tmp_path, "owner", monkeypatch)
    owner.here()
    group.create("owner", owner.address, copies=2)
    with group.changing() as state:
        state["members"]["b"] = {"address": "a:1", "fingerprint": "f", "seen": 1000, "revoked": False}
    listed = {m["name"]: m["state"] for m in group.members(group.load(), clock=lambda: 1001.0)}
    assert listed == {"owner": "alive", "b": "alive"}
    listed = {m["name"]: m["state"] for m in group.members(group.load(), clock=lambda: 1030.0)}
    assert listed["b"] == "suspect"
    assert [n["name"] for n in client.homes(group.load(), "a" * 64)] == []  # b is long silent by now
    with group.changing() as state:
        group.member_list(state, clock=lambda: 1100.0)
    assert "b" not in group.load()["members"]
    group.forget()
    assert group.load() is None
    client.heartbeat()


def test_a_popular_object_gets_one_more_copy(three, facts):
    _repository, project, commit, digest, _data = facts
    owner = three[0]
    owner.here()
    grant = group.OwnerAuthority().grant(project, commit)
    hot: list[str] = []
    clock = [0.0]
    node = service.FabricService(clock=lambda: clock[0], replicate=lambda d, g, reason: hot.append(reason))
    for _ in range(service.HOT_AFTER + 2):
        node._popular(digest, grant)
    assert hot == ["hot"]
    clock[0] = 10_000.0
    node._popular(digest, grant)
    assert hot == ["hot"]
    second = three[1]
    second.here()
    service.keep_copy(digest, iter([(Path(facts[0].root) / "weights.bin").read_bytes()]))
    assert client.own_copy(digest) is not None
    assert client.give(digest, client.own_copy(digest), grant, "hot") >= 1
    client.replicate_later(digest, grant, "home").join(10)
    for node in three:
        node.stop()
    group.forget()
    assert client.give(digest, Path(facts[0].root) / "weights.bin", grant) == 0


def test_the_host_listens_while_in_a_group(tmp_path, monkeypatch):
    listener = service.Host()
    assert listener.wanted() is None and not listener.tick()
    state_mod.enable(["fabric"])
    assert listener.wanted() is None
    group.create("solo", _address())
    assert listener.tick(now=100.0) and listener.tick(now=101.0)
    listener.beat()
    assert listener.problem == ""
    listener.stop()
    group.forget()
    group.create("bad", "8.8.8.8:1")
    assert not service.Host().tick(now=1.0)
    assert client.around(object(), "p", "c" * 64).__class__ is client.Shared
    group.forget()
    marker = object()
    assert client.around(marker, "p", "c" * 64) is marker


def test_commands(tmp_path, monkeypatch, vault):
    from av_driver.core import runtime

    monkeypatch.setattr(runtime, "ensure_runtime", lambda *a, **k: {})

    def av(*args: str, code: int = 0) -> str:
        result = CliRunner().invoke(cli, list(args))
        assert result.exit_code == code, result.output
        return result.output

    av("driver", "enable")
    av("driver", "fabric", "status", code=28)
    av("driver", "enable", "fabric")
    assert "no group" in av("driver", "fabric", "status")
    av("driver", "fabric", "leave", code=15)
    av("driver", "fabric", "revoke", "x", code=15)
    av("driver", "fabric", "create", "--listen", "8.8.8.8:1", code=15)
    address = _address()
    assert "owner" in av("driver", "fabric", "create", "--listen", address, "--name", "one")
    assert "avf1_" in av("driver", "fabric", "token")
    av("driver", "fabric", "join", "--listen", address, code=15)
    av("driver", "fabric", "revoke", "nobody", code=15)
    assert "one (owner)" in av("driver", "fabric", "status")
    assert "Left" in av("driver", "fabric", "leave")


def test_losing_a_node_under_load_never_gives_wrong_bytes(tmp_path, monkeypatch):
    """Three nodes, many reads from several threads; one node dies in the middle. At worst a trip to the registry."""
    repo = tmp_path / "many"
    repo.mkdir()
    monkeypatch.chdir(repo)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    blobs = [os.urandom(40_000) for _ in range(24)]
    for i, blob in enumerate(blobs):
        (repo / f"part{i}.bin").write_bytes(blob)
    for args in (["add", "."], ["commit", "-m", "many", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    repository = storage.open_repository(repo)
    commit, project = repository.resolve("HEAD").commit, repository.project_id
    data = {hashlib.sha256(blob).hexdigest(): blob for blob in blobs}

    class Registry(storage.ObjectSource):
        def capabilities(self):
            return storage.Capabilities(range_reads=False, batch_download=False, resume=False, compressed_objects=False, local=False)

        def read(self, wanted, start=0, end=None, cancel=None):
            yield data[wanted][start:end]

    nodes = [Node(tmp_path, name, monkeypatch) for name in ("owner", "second", "third")]
    owner, second, third = nodes
    try:
        owner.here()
        group.create("owner", owner.address, copies=2)
        store.share(project, str(repo))
        owner.listen()
        for node in (second, third):
            owner.here()
            token = group.new_token()
            node.here()
            client.join(token, node.name, node.address)
            node.listen()
        third.here()
        client.heartbeat()
        reader = client.Shared(Registry(), project, commit)
        wrong: list[str] = []
        done = threading.Event()

        def load() -> None:
            for round_ in range(4):
                for digest, blob in data.items():
                    if b"".join(reader.read(digest)) != blob:
                        wrong.append(digest)
                if round_ == 0:
                    done.set()

        threads = [threading.Thread(target=load) for _ in range(4)]
        for thread in threads:
            thread.start()
        assert done.wait(60)
        second.stop()
        for thread in threads:
            thread.join(120)
        assert not any(t.is_alive() for t in threads) and not wrong
        for thread in reader.giving:
            thread.join(10)
    finally:
        for node in nodes:
            node.stop()

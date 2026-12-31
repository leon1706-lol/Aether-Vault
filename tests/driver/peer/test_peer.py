"""Peer sharing over real TLS on loopback: pairing, what a neighbour may get, and what it cannot do."""
from __future__ import annotations

import hashlib
import os
import socket
import ssl
import struct
import time
import sys
import types
import subprocess
import io

import pytest
from click.testing import CliRunner

from av_driver import api
from av_driver.cache.hydrate import source_of
from av_driver.core import state as state_mod
from av_driver.errors import DriverError
from av_driver.peer import client, host, identity, server, source, store, wire
from av_sdk import storage
from python.av_cli.main import cli

HOST = "127.0.0.1"


def av(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == code, result.output
    return result.output


@pytest.fixture
def vault(repo):
    pytest.importorskip("aether_core")
    (repo / "weights.bin").write_bytes(os.urandom(200_000))
    av("add", ".")
    av("commit", "-m", "first", "--no-upload")
    return repo


@pytest.fixture
def digest(vault):
    return hashlib.sha256((vault / "weights.bin").read_bytes()).hexdigest()


@pytest.fixture
def listening():
    """A paired-computers server on loopback."""
    mine = client.my_identity()
    served = server.PeerServer(mine, server.Paired(mine, "first"), HOST)
    served.start()
    yield served
    served.stop()


def paired(served) -> None:
    """This computer paired with the server (here: itself, which has its own certificate and code)."""
    code = store.new_code(served.address, served.identity.fingerprint)
    client.pair(code, "second")


def project(vault) -> str:
    return storage.open_repository(vault).project_id


def test_pairing_works_once_and_only_in_time(listening):
    code = store.new_code(listening.address, listening.identity.fingerprint)
    found = client.pair(code, "second")
    assert found["fingerprint"] == listening.identity.fingerprint and found["name"] == "second"  # paired with itself, so one entry
    assert store.load()["codes"] == []
    with pytest.raises(DriverError, match="refused"):
        client.pair(code, "second")
    store.new_code(listening.address, listening.identity.fingerprint, clock=lambda: 0.0)
    with store.changing() as data:
        assert data["codes"]
    assert store.use_code("nothing") is False


def test_a_forwarded_address_still_needs_the_named_certificate(listening):
    code = store.new_code("10.255.255.1:1", listening.identity.fingerprint)
    assert client.pair(code, "second", at=listening.address)["address"] == listening.address


def test_an_expired_code_is_refused(listening, monkeypatch):
    code = store.new_code(listening.address, listening.identity.fingerprint)
    with store.changing() as data:
        data["codes"][0]["expires"] = 1
    with pytest.raises(DriverError, match="refused"):
        client.pair(code, "second")


def test_a_code_for_another_certificate_sends_nothing(listening):
    code = store.new_code(listening.address, "0" * 64)
    with pytest.raises(DriverError, match="not the one"):
        client.pair(code, "second")
    assert store.load()["codes"] and not store.load()["peers"]


def test_bad_codes_and_addresses():
    for bad in ("", "avp1_", "avp1_!!!", "nope"):
        with pytest.raises(DriverError, match="not a pairing code"):
            store.read_code(bad)
    for bad in ("1.2.3.4", "host:x", ":5", "1.2.3.4:70000"):
        with pytest.raises(DriverError, match="ADDRESS:PORT"):
            client.split_address(bad)
    for bad in ("8.8.8.8", "0.0.0.0", "example.org", "::"):
        with pytest.raises(DriverError):
            identity.check_address(bad)
    identity.check_address("192.168.1.4")
    with pytest.raises(DriverError, match="not a certificate"):
        identity.pem_fingerprint("hello")
    with pytest.raises(DriverError, match="cannot reach"):
        client.pair(store.new_code("127.0.0.1:9", "0" * 64), "x", connect_seconds=0.3)


def test_names_do_not_collide_and_revoking_names_must_exist():
    assert store.add_peer("pc!", "c1", "f1", "a") == "pc"
    assert store.add_peer("pc", "c2", "f2", "a") == "pc-2"
    assert store.add_peer("other", "c1b", "f1", "b") == "pc"
    with pytest.raises(DriverError, match="no peer"):
        store.revoke("nobody")
    with pytest.raises(DriverError, match="not shared"):
        store.unshare("nothing")


def test_only_shared_projects_and_committed_objects_are_answered(vault, digest, listening, tmp_path):
    paired(listening)
    neighbours = client.Neighbours()
    folder = tmp_path / "in"
    assert neighbours.fetch(project(vault), digest, folder) is None  # nothing shared yet
    store.share(project(vault), str(vault))
    part = neighbours.fetch(project(vault), digest, folder)
    assert part is not None and hashlib.sha256(part.read_bytes()).hexdigest() == digest
    loose = b"not in any commit"
    storage.open_repository(vault).objects.put(hashlib.sha256(loose).hexdigest(), loose)
    assert neighbours.fetch(project(vault), hashlib.sha256(loose).hexdigest(), folder) is None
    assert neighbours.fetch("another-project", digest, folder) is None
    mine = client.my_identity()
    with client.Connection(listening.address, mine, store.load()["peers"]["second"]["cert"]) as link:
        assert link.call({"op": "ping"}) == {"found": True}
        assert link.call({"op": "have", "project": project(vault), "digests": [digest, "0" * 64]})["digests"] == [digest]
        assert link.call({"op": "shell"}) == {"found": False}
    store.revoke("second")
    assert neighbours.fetch(project(vault), digest, folder) is None and neighbours.reachable() == []


def test_without_a_certificate_or_with_an_unknown_one_nothing_is_given(vault, digest, listening, tmp_path):
    store.share(project(vault), str(vault))
    with client.Connection(listening.address, None, None) as link:
        assert link.call({"op": "object", "project": project(vault), "digest": digest}) == {"found": False}
    stranger = identity.make(tmp_path / "stranger")
    with pytest.raises((OSError, ssl.SSLError, DriverError)):
        with client.Connection(listening.address, stranger, None, 2.0) as link:
            link.call({"op": "ping"})


def test_wrong_bytes_are_thrown_away_and_the_neighbour_rests(vault, digest, listening, tmp_path, monkeypatch):
    paired(listening)
    store.share(project(vault), str(vault))
    monkeypatch.setattr(storage.LocalObjects, "read", lambda self, *a, **k: iter([b"junk"]))
    clock = [0.0]
    neighbours = client.Neighbours(clock=lambda: clock[0])
    for _ in range(2):
        assert neighbours.fetch(project(vault), digest, tmp_path / "in") is None
    assert neighbours.reachable() == [] and not list((tmp_path / "in").glob("*"))
    clock[0] = 301.0
    assert [p["name"] for p in neighbours.reachable()] == ["second"]
    assert neighbours.fetch(project(vault), digest, tmp_path / "in") is None
    assert [p["name"] for p in neighbours.reachable()] == ["second"]  # one new failure after the rest is not two


def test_a_silent_neighbour_is_not_waited_for(tmp_path):
    quiet = socket.socket()
    quiet.bind((HOST, 0))
    quiet.listen()
    try:
        store.add_peer("quiet", client.my_identity().cert.read_text(), "f", f"{HOST}:{quiet.getsockname()[1]}")
        assert client.Neighbours().fetch("p", "0" * 64, tmp_path) is None
    finally:
        quiet.close()


def test_a_hostile_client_only_loses_its_connection(listening):
    host_name, port = client.split_address(listening.address)
    with socket.create_connection((host_name, port), timeout=2) as raw:
        raw.sendall(b"GET / HTTP/1.1\r\n\r\n")
        raw.settimeout(2)
        try:
            raw.recv(100)
        except OSError:
            pass
    with client.Connection(listening.address, None, None, 2.0) as link:
        link.socket.sendall(struct.pack(">I", wire.HEADER_LIMIT + 1))
        with pytest.raises((OSError, DriverError)):
            wire.receive(link.stream)


def test_messages_are_bounded():
    def stream(data: bytes):
        return io.BytesIO(data)

    for bad in (struct.pack(">I", 1 << 30), struct.pack(">I", 3) + b"abc", struct.pack(">I", 2) + b"[]", b"\x00"):
        with pytest.raises(DriverError):
            wire.receive(stream(bad))
    out = io.BytesIO()
    wire.send(out, {"a": 1}, iter([b"x" * (wire.BLOCK + 5)]))
    out.seek(0)
    assert wire.receive(out) == {"a": 1} and sum(len(b) for b in wire.blocks(out, 1 << 30)) == wire.BLOCK + 5
    with pytest.raises(DriverError, match="more than"):
        list(wire.blocks(stream(struct.pack(">I", 10) + b"0123456789"), 5))


def test_cluster_nodes_answer_only_what_the_registry_allows(tmp_path):
    made = storage.fabric_authority().new_authority()
    cert, key = tmp_path / "ca.pem", tmp_path / "ca-key.pem"
    cert.write_bytes(made[0].encode())
    key.write_bytes(made[1].encode())
    node = identity.make(tmp_path / "node", (cert, key))
    piece = tmp_path / "piece"
    piece.write_bytes(b"cluster piece")
    digest = hashlib.sha256(b"cluster piece").hexdigest()
    commit = "c" * 64
    asked: list[tuple[str, str, str]] = []

    def may(credential: str, wanted_commit: str, wanted: str) -> bool:
        asked.append((credential, wanted_commit, wanted))
        return credential == "avw_good"

    served = server.PeerServer(node, server.Cluster(cert.read_text(), lambda d: piece if d == digest else None, may), HOST)
    served.start()
    try:
        with client.Connection(served.address, node, cert.read_text(), 2.0) as link:
            assert link.call({"op": "ping"}) == {"found": True}
            assert link.call({"op": "have"}) == {"found": False}
            request = {"op": "object", "digest": digest, "commit": commit, "credential": "avw_bad"}
            assert link.call(request) == {"found": False}
            assert link.call({**request, "credential": ""}) == {"found": False}
            assert link.call({**request, "digest": "0" * 64}) == {"found": False}
            assert link.call({**request, "credential": "avw_good"})["found"]
            assert b"".join(wire.blocks(link.stream, 100)) == b"cluster piece"
        with client.Connection(served.address, None, cert.read_text(), 2.0) as link:
            assert link.call(request) == {"found": False}
    finally:
        served.stop()
    assert asked[-1] == ("avw_good", commit, digest)


def test_the_object_source_asks_the_neighbour_before_the_registry(vault, digest, listening, tmp_path):
    state_mod.enable(["peer"])
    assert not source.active()
    paired(listening)
    store.share(project(vault), str(vault))
    assert source.active()
    repository = storage.open_repository(vault)
    wrapped = source_of(repository)
    assert isinstance(wrapped, source.Neighbourly) and wrapped.has(digest)
    assert b"".join(wrapped.read(digest, 5, 15)) == (vault / "weights.bin").read_bytes()[5:15]
    assert wrapped.local_path(digest).is_file() and wrapped.capabilities().local

    class Nothing(storage.ObjectSource):
        def capabilities(self):
            return storage.Capabilities(range_reads=False, batch_download=False, resume=False, compressed_objects=False, local=False)

        def read(self, *args, **kwargs):
            yield b"from the registry"

        def fetch(self, digest, dest, *, cancel=None, progress=None):
            dest.write_bytes(b"from the registry")
            return dest

    far = source.Neighbourly(Nothing(), project(vault), client.Neighbours())
    whole = (vault / "weights.bin").read_bytes()
    assert b"".join(far.read(digest)) == whole and b"".join(far.read(digest, 10, 20)) == whole[10:20]
    assert not list(source.scratch().glob("*"))
    done: list[int] = []
    assert far.fetch(digest, tmp_path / "out" / "f", progress=done.append).read_bytes() == whole and done == [len(whole)]
    assert b"".join(far.read("0" * 64)) == b"from the registry"
    assert far.fetch("0" * 64, tmp_path / "g").read_bytes() == b"from the registry"


def test_the_listener_runs_only_while_something_needs_it(vault, monkeypatch):
    listener = host.Host()
    assert host.wanted() is None and not listener.tick()
    state_mod.enable(["peer"])
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        address = f"{HOST}:{probe.getsockname()[1]}"
    store.listen(address)
    assert host.wanted() is None
    store.share(project(vault), str(vault))
    assert listener.tick() and listener.address == address and listener.tick()
    assert not host.paused_for(address)
    monkeypatch.setattr(host, "public_network", lambda: True)
    assert host.paused_for("192.168.1.2:1") and not host.paused_for(address)
    store.unshare(project(vault))
    assert not listener.tick()
    store.listen("8.8.8.8:1")
    store.share(project(vault), str(vault))
    assert not listener.tick() and "private" in listener.problem
    listener.stop()


def test_public_network_is_only_a_windows_thing(monkeypatch):
    monkeypatch.setattr(host.sys, "platform", "linux")
    assert host.public_network() is False


def test_a_port_in_use_is_reported():
    taken = socket.socket()
    taken.bind((HOST, 0))
    taken.listen()
    try:
        with pytest.raises(DriverError, match="cannot listen"):
            server.PeerServer(client.my_identity(), server.Paired(client.my_identity(), "x"), HOST, taken.getsockname()[1])
    finally:
        taken.close()


def test_commands(vault, listening, monkeypatch):
    from av_driver.core import runtime

    monkeypatch.setattr(runtime, "ensure_runtime", lambda *a, **k: {})
    av("driver", "enable")
    av("driver", "peer", "list", code=28)
    av("driver", "enable", "peer")
    av("driver", "peer", "pair", code=15)
    assert "avp1_" in av("driver", "peer", "pair", "--listen", "127.0.0.1:47999")
    code = store.new_code(listening.address, listening.identity.fingerprint)
    assert CliRunner().invoke(cli, ["driver", "peer", "pair", code], input="n\n").exit_code == 1
    assert "Paired with" in av("driver", "peer", "pair", code, "--yes")
    av("driver", "peer", "share", str(vault))
    listing = av("driver", "peer", "list")
    assert "shared:" in listing and project(vault) in listing
    av("driver", "peer", "revoke", store.load()["peers"].popitem()[0])
    assert "REVOKED" in av("driver", "peer", "list")
    av("driver", "peer", "unshare", str(vault))
    assert "Nothing is shared" in av("driver", "peer", "list")
    monkeypatch.setattr(host, "public_network", lambda: True)
    api.peer_listen("192.168.7.7:1")
    assert "Paused" in av("driver", "peer", "list")
    monkeypatch.setattr(host, "public_network", lambda: False)
    assert "192.168.7.7:1" in av("driver", "peer", "pair")


def test_a_caller_without_a_certificate_gets_one_answer_and_is_let_go(listening):
    """Pairing needs one exchange. More than that would let a stranger on the network keep every connection slot."""
    served = listening
    with client.Connection(served.address, None, None, 5.0) as link:
        assert link.call({"op": "ping"}) == {"found": False}
        with pytest.raises((DriverError, OSError)):
            link.call({"op": "ping"})


def test_an_unwanted_upload_from_a_stranger_is_not_read(listening):
    served = listening
    with client.Connection(served.address, None, None, 5.0) as link:
        link.stream.write(struct.pack(">I", 12) + b'{"op":"put"}')
        link.socket.settimeout(20)
        started = time.monotonic()
        try:
            link.stream.write(struct.pack(">I", wire.BLOCK) + bytes(wire.BLOCK))  # no end: the server must not wait for one
            link.stream.flush()
            assert wire.receive(link.stream) == {"found": False}
        except (OSError, DriverError):
            pass  # closed with data unread: some systems reset the connection before the answer is taken
        assert time.monotonic() - started < 10


def test_a_malformed_request_only_loses_its_own_connection(listening, capsys):
    served = listening
    paired(served)
    with client.Connection(served.address, client.my_identity(), None, 5.0) as link:
        with pytest.raises((DriverError, OSError)):
            link.call({"op": "have", "digests": 5})
    assert "Traceback" not in capsys.readouterr().err


def test_a_refused_request_of_a_stranger_looks_like_not_here():
    class Refusing(server.Service):
        def trusted(self) -> str:
            return ""

        def handle(self, shown, request):
            raise DriverError("access_denied", "no")

    served = server.PeerServer(client.my_identity(), Refusing(), HOST)
    served.start()
    try:
        with client.Connection(served.address, None, None, 5.0) as link:
            assert link.call({"op": "anything"}) == {"found": False}
    finally:
        served.stop()


def test_a_refused_request_of_a_known_computer_looks_like_not_here(listening):
    paired(listening)
    with client.Connection(listening.address, client.my_identity(), None, 5.0) as link:
        assert link.call({"op": "have", "digests": ["not a digest"]}) == {"found": False}
        assert link.call({"op": "ping"}) == {"found": True}  # the connection stays


def shake(server_id, client_id, trusted: str) -> None:
    """A TLS handshake in memory between the two, the client pinned to the server and the server trusting `trusted`."""
    into_server, from_server, into_client, from_client = (ssl.MemoryBIO() for _ in range(4))
    theirs = identity.server_context(server_id, trusted).wrap_bio(into_server, from_server, server_side=True)
    ours = identity.client_context(client_id, server_id.cert.read_text()).wrap_bio(into_client, from_client,
                                                                                   server_hostname=identity.SERVER_NAME)
    for _ in range(4):
        for side, out, other in ((ours, from_client, into_server), (theirs, from_server, into_client)):
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass
            other.write(out.read())
    assert theirs.getpeercert(binary_form=True)


def test_every_paired_computer_is_let_in(tmp_path):
    server_id = identity.make(tmp_path / "server")
    clients = []
    for number in range(3):
        clients.append(identity.make(tmp_path / f"client{number}"))
        time.sleep(1.1)  # certificates of one name were told apart by nothing but their age
    trusted = "".join(c.cert.read_text() for c in clients)
    for client_id in clients:
        shake(server_id, client_id, trusted)


def test_an_old_certificate_is_replaced_only_while_nothing_is_paired(monkeypatch):
    monkeypatch.setattr(identity, "shared_name", lambda cert: True)
    first = client.my_identity()
    assert client.my_identity().fingerprint != first.fingerprint
    store.add_peer("other", "certificate", "fingerprint", "")
    kept = client.my_identity()
    assert client.my_identity().fingerprint == kept.fingerprint
    store.revoke("other")
    assert client.my_identity().fingerprint != kept.fingerprint


def test_the_listener_takes_a_renewed_certificate(listening, monkeypatch):
    listener = host.Host()
    monkeypatch.setattr(host, "wanted", lambda: f"{HOST}:{free_port()}")
    address = host.wanted()
    monkeypatch.setattr(host, "wanted", lambda: address)
    assert listener.tick()
    first = listener.server
    assert listener.tick() and listener.server is first
    (identity.make(client.driver_home() / "peer").cert).unlink()
    assert listener.tick() and listener.server is not first
    listener.stop()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


def test_the_network_is_asked_about_without_making_a_neighbour_wait(monkeypatch):
    answers, asked = ["Public", "Private"], []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(host, "_network", (0.0, False))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: asked.append(1) or types.SimpleNamespace(stdout=answers.pop(0)))
    assert host.public_network() is True and host.public_network() is True and len(asked) == 1
    monkeypatch.setattr(host, "_network", (time.monotonic() - host.NETWORK_CHECK_SECONDS - 1, True))
    started: list = []
    later = lambda target, daemon: types.SimpleNamespace(start=lambda: started.append(target))
    # host's own name only: replacing threading.Thread itself breaks any Timer made while the patch is on
    monkeypatch.setattr(host, "threading", types.SimpleNamespace(Thread=later))
    assert host.public_network() is True and host.public_network() is True and len(started) == 1 and len(asked) == 1
    started[0]()
    assert host.public_network() is False

    def missing(*a, **k):
        raise OSError("no powershell")

    monkeypatch.setattr(subprocess, "run", missing)
    monkeypatch.setattr(host, "_network", (0.0, False))
    assert host.public_network() is True


def test_a_listener_asks_about_the_network_before_the_first_neighbour():
    mine, asked = client.my_identity(), []
    served = server.PeerServer(mine, server.Paired(mine, "first"), HOST, paused=lambda: bool(asked.append(1)))
    served.start()
    served.stop()
    assert asked == [1]

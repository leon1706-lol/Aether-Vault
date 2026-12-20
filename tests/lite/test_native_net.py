"""The native HTTP(S) client and downloader (src/net_http.cpp, net_fetch.cpp) against a server that says exactly what
each case needs, right or wrong."""
from __future__ import annotations

import datetime
import hashlib
import os
import ipaddress
import json
import socket
import ssl
import struct
import threading

import pytest

from python.av_cli import core

native = core._get_aether_core()
pytestmark = pytest.mark.skipif(native is None or not hasattr(native, "download_objects"),
                                reason="aether_core is not built with the downloader")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plain(body: bytes, status: str = "200 OK", extra: str = "") -> bytes:
    return f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{extra}\r\n".encode() + body


def chunked(body: bytes, size: int = 700) -> bytes:
    out = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
    for at in range(0, len(body), size):
        piece = body[at:at + size]
        out += f"{len(piece):x};ext=1\r\n".encode() + piece + b"\r\n"
    return out + b"0\r\nTrailer: x\r\n\r\n"


def frame(data: bytes, name: str | None = None) -> bytes:
    return (name or digest(data)).encode() + struct.pack(">Q", len(data)) + data


class Server:
    """Answers each request with `respond(method, path, body) -> bytes`; a `Connection: close` answer closes."""

    def __init__(self, respond, context: ssl.SSLContext | None = None):
        self.respond, self.context, self.requests = respond, context, []
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(32)
        self.port = self.listener.getsockname()[1]
        self.url = f"{'https' if context else 'http'}://127.0.0.1:{self.port}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        try:
            if self.context:
                connection = self.context.wrap_socket(connection, server_side=True)
            pending = b""
            while True:
                while b"\r\n\r\n" not in pending:
                    received = connection.recv(65536)
                    if not received:
                        return
                    pending += received
                head, pending = pending.split(b"\r\n\r\n", 1)
                lines = head.decode("latin-1").split("\r\n")
                method, path = lines[0].split(" ")[:2]
                headers = dict(line.split(": ", 1) for line in lines[1:])
                length = int(headers.get("Content-Length", 0))
                while len(pending) < length:
                    pending += connection.recv(65536)
                body, pending = pending[:length], pending[length:]
                self.requests.append((method, path, headers, body))
                answer = self.respond(method, path, body)
                connection.sendall(answer)
                if b"Connection: close" in answer or not answer:
                    return
        except (OSError, ssl.SSLError):
            pass
        finally:
            connection.close()

    def close(self):
        self.listener.close()


@pytest.fixture
def serve():
    started = []

    def start(respond, context=None):
        started.append(Server(respond, context))
        return started[-1]

    yield start
    for server in started:
        server.close()


def fetch(url, store, hashes, headers=None, tiny=()):
    native.download_objects(url, headers or {}, 5, str(store), list(hashes), list(tiny))


def stored(store):
    return {p.parent.name + p.name: p.read_bytes() for p in store.rglob("*") if p.is_file()}


def objects(count, size=3000):
    return {digest(data): data for data in (bytes([i % 256]) * size + str(i).encode() for i in range(count))}


@pytest.mark.parametrize("framing", [plain, chunked, lambda b: plain(b, extra="Connection: close\r\n")],
                         ids=["content-length", "chunked", "closing"])
def test_objects_arrive_whole_whatever_the_framing(serve, tmp_path, framing):
    wanted = objects(12)
    server = serve(lambda method, path, body: framing(wanted[path.rsplit("/", 1)[1]]))
    fetch(server.url + "/base/", tmp_path, wanted, {"Authorization": "Bearer t"})
    assert stored(tmp_path) == wanted
    method, path, headers, _ = server.requests[0]
    assert method == "GET" and path.startswith("/base/api/objects/") and headers["Authorization"] == "Bearer t"


@pytest.mark.parametrize("answer", [
    b"", b"garbage\r\n\r\n", b"HTTP/1.1 abc OK\r\n\r\n", b"HTTP/1.1 100 Continue\r\n\r\n", b"HTTP/2 200\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nno colon\r\n\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabc",
    b"HTTP/1.1 200 OK\r\nContent-Length: x\r\nConnection: close\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\nConnection: close\r\n\r\nshort",
    b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nno length",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\nConnection: close\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\nzz\r\n",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n1\r\naXX\r\n0\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nConnection: close\r\nX: " + b"y" * 70000 + b"\r\n\r\n",
    b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n", b"HTTP/1.1 304 Not Modified\r\nConnection: close\r\n\r\n",
    plain(b"missing", "404 Not Found"), plain(b"not the object"),
])
def test_a_wrong_answer_is_an_error_and_stores_nothing(serve, tmp_path, answer):
    server = serve(lambda *request: answer)
    with pytest.raises(RuntimeError):
        fetch(server.url, tmp_path, [digest(b"wanted")])
    # No object, and no empty leftover; bytes that did arrive stay as `.part` for Python to resume.
    assert all(name.endswith(".part") and data for name, data in stored(tmp_path).items())


def test_an_unfinished_download_is_left_for_python_to_resume(serve, tmp_path):
    name = digest(b"data")
    (tmp_path / name[:2]).mkdir(parents=True)
    (tmp_path / name[:2] / (name[2:] + ".part")).write_bytes(b"da")
    server = serve(lambda *request: plain(b"data"))
    with pytest.raises(RuntimeError, match="resumed"):
        fetch(server.url, tmp_path, [name])


@pytest.mark.parametrize("framing", [plain, chunked])
def test_many_tiny_objects_travel_in_batches(serve, tmp_path, framing):
    wanted = objects(300, size=40)

    def respond(method, path, body):
        assert (method, path) == ("POST", "/api/sync/batch-download")
        return framing(b"".join(frame(wanted[name]) for name in json.loads(body)))

    server = serve(respond)
    fetch(server.url, tmp_path, wanted, tiny=wanted)
    assert stored(tmp_path) == wanted and len(server.requests) == 2  # 256 and 44


@pytest.mark.parametrize("bad", ["omitted", "wrong bytes", "unasked", "huge", "torn", "refused"])
def test_what_a_batch_does_not_deliver_is_fetched_one_by_one(serve, tmp_path, bad):
    wanted = objects(20, size=40)
    first = next(iter(wanted))

    def respond(method, path, body):
        if method == "GET":
            return plain(wanted[path.rsplit("/", 1)[1]])
        rest = b"".join(frame(wanted[name]) for name in wanted if name != first)
        if bad == "wrong bytes":
            return plain(rest + frame(b"other", first))
        if bad == "unasked":
            return plain(frame(b"stranger") + rest)
        if bad == "huge":
            return plain(first.encode() + struct.pack(">Q", 1 << 40))
        if bad == "torn":
            return plain(rest + frame(wanted[first])[:50])
        if bad == "refused":
            return plain(b"no", "500 Internal Server Error")
        return plain(rest)

    server = serve(respond)
    fetch(server.url, tmp_path, wanted, tiny=wanted)
    assert stored(tmp_path) == wanted
    assert any(request[0] == "GET" for request in server.requests)


def test_few_tiny_objects_are_not_batched(serve, tmp_path):
    wanted = objects(3, size=40)
    server = serve(lambda method, path, body: plain(wanted[path.rsplit("/", 1)[1]]))
    fetch(server.url, tmp_path, wanted, tiny=wanted)
    assert stored(tmp_path) == wanted and {r[0] for r in server.requests} == {"GET"}


@pytest.mark.parametrize("url", [
    "ftp://host", "http://", "http://ho st", "http://user@host", "http://host?q", "http://host#f", "http://ho\\st",
    "http://host:0", "http://host:70000", "http://host:abc", "http://[::1", "http://[::1]x", "http://ü.example",
])
def test_a_url_the_client_cannot_use_is_refused(tmp_path, url):
    with pytest.raises(RuntimeError):
        fetch(url, tmp_path, [digest(b"x")])


@pytest.mark.parametrize("url", ["http://[::1]:1", "http://[::1]", "http://127.0.0.1:1", "https://127.0.0.1:1"])
def test_nobody_listening_is_an_error(tmp_path, url):
    with pytest.raises(RuntimeError):
        native.download_objects(url, {}, 1, str(tmp_path), [digest(b"x")])


def test_bad_names_and_headers_are_refused_before_anything_is_sent(serve, tmp_path):
    server = serve(lambda *request: plain(b""))
    with pytest.raises(RuntimeError, match="object id"):
        fetch(server.url, tmp_path, ["../x"])
    with pytest.raises(RuntimeError, match="header"):
        fetch(server.url, tmp_path, [digest(b"x")], {"X": "a\r\nInjected: 1"})
    assert server.requests == []


def certificate(tmp_path, host="127.0.0.1"):
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "av-test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    alternative = [x509.IPAddress(ipaddress.ip_address(host))] if host[0].isdigit() else [x509.DNSName(host)]
    built = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
             .not_valid_after(now + datetime.timedelta(days=1))
             .add_extension(x509.SubjectAlternativeName(alternative), critical=False)
             .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
             .sign(key, hashes.SHA256()))
    cert_file, key_file = tmp_path / f"{host}.crt", tmp_path / f"{host}.key"
    cert_file.write_bytes(built.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return cert_file, context


def test_an_untrusted_certificate_is_refused(serve, tmp_path, monkeypatch):
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    _, context = certificate(tmp_path)
    server = serve(lambda *request: plain(b"x"), context)
    with pytest.raises(RuntimeError):
        fetch(server.url, tmp_path / "store", [digest(b"x")])
    assert server.requests == []


@pytest.mark.skipif(not native.tls_backend().startswith("OpenSSL"), reason="only OpenSSL reads a test CA file")
def test_https_with_a_trusted_authority(serve, tmp_path, monkeypatch):
    wanted = objects(4, size=200_000)
    respond = lambda method, path, body: plain(wanted[path.rsplit("/", 1)[1]])  # noqa: E731
    for variable, host in (("REQUESTS_CA_BUNDLE", "127.0.0.1"), ("SSL_CERT_FILE", "localhost")):
        monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
        cert, context = certificate(tmp_path, host)
        monkeypatch.setenv(variable, str(cert))
        server = serve(respond, context)
        fetch(f"https://{host}:{server.port}", tmp_path / host, wanted)
        assert stored(tmp_path / host) == wanted
    # The name has to match: a certificate for one host is no certificate for another.
    cert, context = certificate(tmp_path, "other.example")
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    with pytest.raises(RuntimeError):
        fetch(serve(respond, context).url, tmp_path / "refused", wanted)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "missing.pem"))
    with pytest.raises(RuntimeError, match="TLS"):
        fetch(serve(respond, context).url, tmp_path / "refused", wanted)


@pytest.mark.skipif(os.name == "nt", reason="creating links needs privileges on Windows")
@pytest.mark.parametrize("batched", [False, True], ids=["single", "batch"])
def test_a_linked_part_file_is_never_written_through(serve, tmp_path, batched):
    wanted = objects(20 if batched else 1, size=10)
    victim, store = tmp_path / "victim", tmp_path / "store"
    victim.write_text("keep me")
    for name in wanted:
        (store / name[:2]).mkdir(parents=True, exist_ok=True)
        (store / name[:2] / (name[2:] + ".part")).symlink_to(victim)
    server = serve(lambda method, path, body: plain(b"".join(map(frame, wanted.values())) if method == "POST"
                                                    else wanted[path.rsplit("/", 1)[1]]))
    fetch(server.url, store, wanted, tiny=wanted if batched else ())
    assert stored(store) == wanted and victim.read_text() == "keep me"

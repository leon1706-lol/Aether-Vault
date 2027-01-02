"""A source behind a slow line that drops connections: everything still arrives with the right bytes."""
from __future__ import annotations

import functools
import hashlib
import json
import socket
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from av_cli.main import cli
from click.testing import CliRunner

DELAY = 0.15          # each way: 300 ms there and back
BYTES_A_SECOND = 125_000  # 1 Mbit/s
FILES = {"a.bin": bytes(range(256)) * 600, "sub/b.bin": b"b" * 90_000, "c.txt": b"short\n"}
MOST_REQUESTS = 600  # a whole run needs about 100


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Line:
    """Forwards TCP with delay and a bandwidth limit; the first `cuts` answers over `cut_after` bytes are cut off."""

    def __init__(self, port: int, cuts: int, cut_after: int = 40_000) -> None:
        self.port, self.cuts, self.cut_after, self.done = port, cuts, cut_after, 0
        self.lock = threading.Lock()
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.address = f"http://127.0.0.1:{self.listener.getsockname()[1]}/"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            server = socket.create_connection(("127.0.0.1", self.port))
            for source, target, answers in ((client, server, False), (server, client, True)):
                threading.Thread(target=self._pump, args=(source, target, answers), daemon=True).start()

    def _pump(self, source: socket.socket, target: socket.socket, answers: bool) -> None:
        sent = 0
        try:
            while block := source.recv(8192):
                time.sleep(DELAY if not sent else len(block) / BYTES_A_SECOND)
                if answers and sent + len(block) > self.cut_after:
                    with self.lock:
                        cut = self.done < self.cuts
                        self.done += cut
                    if cut:
                        break
                target.sendall(block)
                sent += len(block)
        except OSError:
            pass
        for end in (source, target):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


@pytest.fixture
def web(tmp_path):
    root = tmp_path / "web"
    for name, data in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def bounded(monkeypatch):
    """A run that asks without end fails with what it asked, in place of running into the time limit of the CI job."""
    from av_integrations import remotes_io

    asked: list[str] = []
    real = remotes_io._http_answer

    def counted(method, url, **kwargs):
        asked.append(f"{method} {url}")
        assert len(asked) <= MOST_REQUESTS, f"more than {MOST_REQUESTS} requests, the last: {asked[-8:]}"
        return real(method, url, **kwargs)

    monkeypatch.setattr(remotes_io, "_http_answer", counted)


def run(*args):
    done = CliRunner().invoke(cli, ["--output", "json", *args])
    assert done.exception is None or isinstance(done.exception, SystemExit), repr(done.exception)
    return done.exit_code, json.loads(done.output.strip().splitlines()[-1])


@pytest.mark.parametrize("cuts", [0, 2])
def test_a_slow_line_that_drops_connections_loses_nothing(web, tmp_path, monkeypatch, cuts):
    line = Line(web, cuts)
    into = tmp_path / "into"
    code, _ = run("connection", "add", "far", "--kind", "storage", "--no-secret", "--allow-private")
    assert code == 0
    code, answer = run("migrate", "from", "storage", line.address, "--connection", "far", "--into", str(into), "--yes")
    for _ in range(3):  # a paused run says so with exit code 30 and goes on where it stopped
        if code != 30:
            break
        monkeypatch.chdir(into)
        code, answer = run("migrate", "resume", answer["data"]["id"])
    line.listener.close()
    assert code == 0, answer
    assert line.done == cuts
    [commit] = [json.loads(p.read_text("utf-8")) for p in (into / ".av" / "commits").glob("*.json")
                if "a.bin" in json.loads(p.read_text("utf-8"))["tree"]]
    assert {path: entry["hash"] for path, entry in commit["tree"].items() if path in FILES} == {
        path: hashlib.sha256(data).hexdigest() for path, data in FILES.items()}

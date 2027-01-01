"""One bandwidth limit for all mounts together, wrong bytes set aside, and no credential sent along a redirect."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from av_engine.client import VaultClient
from av_driver.io import limiter as limiter_mod
from av_driver.io.engine import Engine
from av_driver.io.limiter import Limiter
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource

pytestmark = pytest.mark.usefixtures("traced")


def test_two_transfers_together_stay_under_the_one_limit():
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    shared = Limiter(1000, burst=100, clock=lambda: now[0], sleep=sleep)
    first, second = (Limiter(None, total=shared) for _ in range(2))
    for part in (first, second) * 5:
        assert part.acquire(100)
    assert now[0] >= 0.9  # 1000 bytes at 1000 per second, after a burst of 100
    assert not first.acquire(100, cancel=lambda: True)


def test_the_configured_limit_is_one_object_per_process():
    assert limiter_mod.total(None) is None and limiter_mod.total(0) is None
    assert limiter_mod.total(80) is limiter_mod.total(80) and limiter_mod.total(80).rate == 10_000


def test_bytes_that_are_wrong_twice_are_set_aside(tmp_path):
    source = FaultySource()
    digest = source.add(b"weights" * 100)
    source.script[digest] = ["bad", "bad"]
    engine = Engine(source, tmp_path / "partial", sleep=lambda s: None)
    try:
        with pytest.raises(StorageError):
            engine.submit(digest, 700).result(20)
    finally:
        engine.close()
    assert [p.name for p in (tmp_path / "quarantine").iterdir()] == [f"{digest}.download"]
    assert not list((tmp_path / "partial").glob("*"))


def test_one_bad_arrival_leaves_nothing_behind(tmp_path):
    source = FaultySource()
    digest = source.add(b"weights" * 100)
    source.script[digest] = ["bad"]
    engine = Engine(source, tmp_path / "partial", sleep=lambda s: None)
    try:
        engine.submit(digest, 700).result(20)
    finally:
        engine.close()
    assert not (tmp_path / "quarantine").exists()


def test_the_token_does_not_follow_a_redirect_to_another_host():
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers["Host"].startswith("127.0.0.1"):
                seen.append(self.headers["Authorization"])
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_address[1]}/elsewhere")
            else:
                seen.append(self.headers["Authorization"])
                self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = VaultClient(f"http://127.0.0.1:{server.server_address[1]}", "secret-token")
        with pytest.raises(Exception):
            list(client.open_object("a" * 64))
        client.close()
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ["Bearer secret-token", None]

"""Threat: another program speaks to the runtime without knowing the secret, or repeats a request it saw."""
from __future__ import annotations

import time

from av_driver.core import ipc

SECRET = b"s" * 32


def request(nonce: int, ts: int, secret: bytes = SECRET, method: str = "ping") -> dict:
    return {"method": method, "params": {}, "nonce": nonce, "ts": ts, "mac": ipc.sign_request(secret, method, {}, nonce, ts)}


def test_only_a_fresh_signed_request_passes_once():
    server = ipc.Server({}, SECRET)
    try:
        now = int(time.time())
        assert server.authorize(request(1, now)) == "accept"
        assert server.authorize(request(1, now)) == "replay"
        assert server.authorize(request(2, now - 3600)) == "stale"
        assert server.authorize(request(3, now, secret=b"x" * 32)) == "bad_mac"
        assert server.authorize({**request(4, now), "method": "shutdown"}) == "bad_mac"  # a signature covers the method
        assert server.authorize({"method": "ping"}) == "bad_mac"
    finally:
        server.server_close()


def test_a_frame_that_is_not_an_object_only_closes_its_connection():
    server = ipc.Server({}, SECRET)

    class Stream:
        sent, data = b"", bytearray(ipc.frame_encode([1, 2]))

        def settimeout(self, seconds):
            pass

        def recv(self, count):
            chunk, self.data = bytes(self.data[:count]), self.data[count:]
            return chunk

        def sendall(self, data):
            self.sent += data

    try:
        stream = Stream()
        ipc._Connection(server, stream).handle()
        assert stream.sent == b""
    finally:
        server.server_close()

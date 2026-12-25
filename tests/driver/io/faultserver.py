"""The stub registry with faults on the wire: a reset, a stall, a cut answer, a wrong length, a refusal, a restart and a
narrow line. `script[digest]` is used up one request at a time; a request after it is answered normally."""
from __future__ import annotations

import re
import socket
import threading
import time

from tests.driver.stubregistry import StubRegistry


class FaultServer(StubRegistry):
    def __init__(self, repo, port: int = 0):
        super().__init__(repo, port=port)
        self.script: dict[str, list] = {}
        self.stall_seconds = 3.0
        self.bytes_per_second = 0
        self.released = threading.Event()
        self.fault = self._fault
        self._connections: list[socket.socket] = []
        accept = self.server.get_request

        def remembered():
            connection, address = accept()
            self._connections.append(connection)
            return connection, address

        self.server.get_request = remembered

    def _fault(self, handler, digest: str, data: bytes) -> bool:
        kind = self.script[digest].pop(0) if self.script.get(digest) else None
        if kind is None and not self.bytes_per_second:
            return False
        if kind in (401, 429, 503):
            handler._send(kind, headers={"Retry-After": "1"})
            return True
        if kind == "reset":
            handler.close_connection = True
            handler.connection.shutdown(socket.SHUT_RDWR)
            return True
        ranged = re.fullmatch(r"bytes=(\d+)-(\d*)", handler.headers.get("Range") or "")
        lo = int(ranged.group(1)) if ranged else 0
        hi = int(ranged.group(2)) if ranged and ranged.group(2) else len(data) - 1
        body = data[lo:hi + 1]
        claimed = len(body) // 2 if kind == "short" else len(body)  # "short": a length that is a lie
        handler.send_response(206 if ranged else 200)
        handler.send_header("Content-Length", str(claimed))
        if ranged:
            handler.send_header("Content-Range", f"bytes {lo}-{hi}/{len(data)}")
        handler.end_headers()
        if kind == "short":
            handler.wfile.write(body[:claimed])
        elif kind in ("truncate", "stall"):
            handler.wfile.write(body[:len(body) // 2])
            handler.wfile.flush()
            if kind == "stall":
                self.released.wait(self.stall_seconds)
            handler.close_connection = True
        else:
            for at in range(0, len(body), 4096):
                handler.wfile.write(body[at:at + 4096])
                time.sleep(min(len(body) - at, 4096) / self.bytes_per_second if self.bytes_per_second else 0)
        return True

    def stop(self) -> None:
        self.released.set()
        super().stop()
        for connection in self._connections:  # a server that goes away takes its kept connections with it
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

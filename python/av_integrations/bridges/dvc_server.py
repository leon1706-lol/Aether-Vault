"""The HTTP remote DVC pushes to and pulls from: loopback only, one token, only DVC's content paths."""
from __future__ import annotations

import hmac
import os
import re
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO

from .store import BridgeError, Store

TOKEN_HEADER = "X-AV-Token"
MAX_FILE = 1 << 40
FOLD_AFTER = 5.0
# DVC 3 names content by its MD5: files/md5/<2>/<30>, a folder's list with `.dir`
_PATH = re.compile(r"/files/md5/([0-9a-f]{2})/([0-9a-f]{30})(\.dir)?")


class DvcServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, repo_root: Path, port: int, token: str) -> None:
        self.store = Store(repo_root, "dvc")
        self.store.fold()  # what a stopped server left behind
        self.token, self.lock, self.last_upload = token, threading.Lock(), 0.0
        self.temporary = repo_root / ".av" / "tmp" / "bridge-dvc"
        self.temporary.mkdir(parents=True, exist_ok=True)
        super().__init__(("127.0.0.1", port), _Handler)

    def temporary_file(self) -> Path:
        handle, name = tempfile.mkstemp(dir=self.temporary)
        os.close(handle)
        return Path(name)

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a client that went away is not news
            super().handle_error(request, client_address)

    def service_actions(self) -> None:
        if self.last_upload and time.monotonic() - self.last_upload >= FOLD_AFTER:
            self.close_session()

    def close_session(self) -> None:
        with self.lock:
            self.store.fold()
            self.last_upload = 0.0


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: DvcServer
    timeout = 120

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def _reply(self, status: int, length: int = 0) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(length))
        if status >= 400:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()

    def _asked(self) -> tuple[str, str] | None:
        """(name in the repository, expected MD5), or None after the refusal was sent."""
        given = self.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(given.encode("utf-8", "replace"), self.server.token.encode()):
            self._reply(401)
            return None
        match = _PATH.fullmatch(self.path)
        if not match:
            self._reply(404)
            return None
        return self.path[1:], match.group(1) + match.group(2)

    def do_HEAD(self) -> None:
        found = self._asked()
        if found:
            with self.server.lock:
                entry = self.server.store.entry(found[0])
            self._reply(200, int(entry.get("size", 0))) if entry else self._reply(404)

    def do_GET(self) -> None:
        found = self._asked()
        if not found:
            return
        name, md5 = found
        target = self.server.temporary_file()
        try:
            with self.server.lock:
                if not self.server.store.entry(name):
                    return self._reply(404)
                # a folder list is stored under its MD5 too, so every answer is checked
                self.server.store.write(name, target, expected=md5, algorithm="md5")
            self._reply(200, target.stat().st_size)
            with open(target, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    self.wfile.write(block)
        except BridgeError:
            self._reply(500)
        finally:
            target.unlink(missing_ok=True)

    def _body(self, out: BinaryIO) -> bool:
        """Copies the request body to `out`; False when it is cut short, malformed or too large."""
        chunked = self.headers.get("Transfer-Encoding", "").lower() == "chunked"
        total = 0
        while True:
            if chunked:
                try:
                    size = int(self.rfile.readline(64).split(b";")[0].strip(), 16)
                except ValueError:
                    return False
            else:
                size = int(self.headers.get("Content-Length") or -1)
            total += size
            if size < 0 or total > MAX_FILE:
                return False
            left = size
            while left:
                block = self.rfile.read(min(left, 1 << 20))
                if not block:
                    return False
                out.write(block)
                left -= len(block)
            if not chunked:
                return True
            if self.rfile.readline(8) != b"\r\n":
                return False
            if not size:
                return True

    def do_PUT(self) -> None:
        found = self._asked()
        if not found:
            return
        name, md5 = found
        target = self.server.temporary_file()
        try:
            with open(target, "wb") as out:
                whole = self._body(out)
            if not whole:
                return self._reply(400)
            with self.server.lock:
                self.server.store.add(name, target, expected=md5, algorithm="md5")
                self.server.last_upload = time.monotonic()
            self._reply(201)
        except BridgeError:
            self._reply(422)
        finally:
            target.unlink(missing_ok=True)

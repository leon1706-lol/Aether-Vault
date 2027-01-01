"""A small registry stand-in for the Driver tests: the read side of the API (health, projects, refs, commits, objects
with ranges, batch download) served from a local repository, with switches that make it misbehave. It is the base of
the fault server used by the I/O tests."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from av_engine import objstore
from av_core.signing import canonical_commit_bytes


class StubRegistry:
    def __init__(self, repo: Path, project_id: str = "proj-1", name: str = "demo", port: int = 0):
        self.repo, self.project_id, self.name = Path(repo), project_id, name
        self.ignore_ranges = False      # answer 200 with the whole object
        self.wrong_range = False        # answer 206 with another Content-Range
        self.drop_payload = False       # commit rows without their original payload
        self.status_for_objects = 0     # force this status on every object request
        self.redirect_objects_to = ""   # answer 302 with this absolute URL (a CDN on another host)
        self.flip_byte_in: set[str] = set()   # digests whose served bytes are damaged
        self.fault = None                # (handler, digest, data) -> True when it answered in its own way
        self.health_driver: dict | str | None = {"range_reads": True, "batch_download": True}
        self.requests: list[tuple[str, str, str]] = []  # method, path, Range header
        self.auth_seen: list[str | None] = []           # the Authorization header of every request
        self.branches = {"main": self._head()}
        self.tags: dict[str, str] = {}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # noqa: D401 - silence the default stderr log
                pass

            def _send(self, status: int, body: bytes = b"", headers: dict | None = None, ctype: str = "application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, value, status: int = 200):
                self._send(status, json.dumps(value).encode())

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                path = self.path.split("?")[0]
                stub.requests.append((self.command, path, self.headers.get("Range", "")))
                stub.auth_seen.append(self.headers.get("Authorization"))
                if path == "/api/health":
                    if stub.health_driver == "broken":
                        return self._send(200, b"not json")
                    body = {"status": "ok", "version": "stub", "object_encodings": []}
                    if stub.health_driver is not None:
                        body["driver"] = stub.health_driver
                    return self._json(body)
                if path == "/api/projects":
                    return self._json({"projects": [{"project_id": stub.project_id, "project_name": stub.name}]})
                if path == "/api/refs":
                    refs = {f"{stub.project_id}/{b}": h for b, h in stub.branches.items()}
                    refs.update({f"{stub.project_id}/tags/{t}": h for t, h in stub.tags.items()})
                    return self._json(refs)
                if m := re.fullmatch(r"/api/refs/(.+)", path):
                    name = m.group(1)
                    prefix = f"{stub.project_id}/"
                    found = None
                    if name.startswith(prefix + "tags/"):
                        found = stub.tags.get(name[len(prefix + "tags/"):])
                    elif name.startswith(prefix):
                        found = stub.branches.get(name[len(prefix):])
                    return self._json({"ref": name, "commit_hash": found, "kind": "branch", "meta": {}}) if found else self._json({}, 404)
                if m := re.fullmatch(r"/api/commits/([0-9a-f]{64})", path):
                    row = stub.commit_row(m.group(1))
                    return self._json(row) if row else self._json({}, 404)
                if m := re.fullmatch(r"/api/objects/([0-9a-f]{64})", path):
                    return self._object(m.group(1))
                self._json({}, 404)

            def _object(self, digest: str):
                if stub.status_for_objects:
                    return self._send(stub.status_for_objects)
                if stub.redirect_objects_to:
                    clean = digest.replace("\r", "").replace("\n", "")
                    return self._send(302, b"", {"Location": stub.redirect_objects_to + "/" + clean})
                # only files the repository already holds are served: the request never becomes part of a path
                file = {f.parent.name + f.name: f for f in (stub.repo / ".av" / "objects").glob("??/*")}.get(digest)
                if file is None:
                    return self._send(404)
                data = b"".join(objstore.iter_object(file))
                if digest in stub.flip_byte_in and data:
                    data = bytes([data[0] ^ 1]) + data[1:]
                if stub.fault is not None and stub.fault(self, digest, data):
                    return None
                spec = self.headers.get("Range")
                if spec and not stub.ignore_ranges and (m := re.fullmatch(r"bytes=(\d+)-(\d*)", spec)):
                    lo = int(m.group(1))
                    hi = int(m.group(2)) if m.group(2) else len(data) - 1
                    if lo >= len(data):
                        return self._send(416)
                    hi = min(hi, len(data) - 1)
                    shown = f"bytes {lo + 1 if stub.wrong_range else lo}-{hi}/{len(data)}"
                    return self._send(206, data[lo:hi + 1], {"Content-Range": shown}, "application/octet-stream")
                self._send(200, data, ctype="application/octet-stream")

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _head(self) -> str:
        commits = sorted((self.repo / ".av" / "commits").glob("*.json"), key=lambda p: p.stat().st_mtime)
        return commits[-1].stem if commits else ""

    def commit_row(self, digest: str) -> dict | None:
        path = {f.stem: f for f in (self.repo / ".av" / "commits").glob("*.json")}.get(digest)
        if path is None:
            return None
        commit = json.loads(path.read_text(encoding="utf-8"))
        row = {"hash": digest, "tree": commit["tree"], "parents": commit.get("parents", []), "timestamp": commit["timestamp"],
               "message": commit.get("message", ""), "author": commit.get("author"), "project_id": self.project_id,
               "project_name": self.name}
        if not self.drop_payload:
            payload = {k: v for k, v in commit.items() if k not in ("hash", "signature")}
            row["payload"] = base64.b64encode(zlib.compress(canonical_commit_bytes(payload))).decode()
            assert hashlib.sha256(canonical_commit_bytes(payload)).hexdigest() == digest
        return row

    def count(self, method: str, needle: str) -> int:
        return sum(1 for m, p, _ in self.requests if m == method and needle in p)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

"""The HTTP source against a small server: with and without ranges, JSON and HTML listings, ETags and dates."""
from __future__ import annotations

import hashlib
import json
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

import pytest

from av_sdk import storage

lake = storage.data_sources()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, files, ranges, listing, etags, *args):
        self.files, self.ranges, self.listing, self.etags = files, ranges, listing, etags
        super().__init__(*args)

    def log_message(self, *args):
        pass

    def _send(self, code, body, headers=(), head=False):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self._answer(head=True)

    def do_GET(self):
        self._answer()

    def _answer(self, head=False):
        path = unquote(self.path.lstrip("/"))
        if path == "" or path.endswith("/"):
            names = {}
            for name in self.files:
                if name.startswith(path):
                    first, slash, _ = name[len(path):].partition("/")
                    names[first] = bool(slash)
            if self.listing == "json":
                body = json.dumps([{"name": n, "type": "directory" if d else "file"} for n, d in names.items()]).encode()
            else:
                body = "".join(f'<a href="{quote(n)}{"/" if d else ""}">{n}</a>' for n, d in names.items()).encode()
                body += b'<a href="../">up</a><a href="?C=M">sort</a><a href="http://elsewhere/x">x</a>'
            return self._send(200, body, head=head)
        if path == "moved":
            return self._send(302, b"", [("Location", "/a.txt")], head=head)
        if path == "secret":
            return self._send(403, b"", head=head)
        if path not in self.files:
            return self._send(404, b"", head=head)
        data = self.files[path]
        headers = [("Last-Modified", "Thu, 01 Jan 2026 00:00:00 GMT")]
        if self.etags:
            headers.append(("ETag", f'"{hashlib.sha256(data).hexdigest()[:16]}"'))
        wanted = self.headers.get("Range")
        if wanted and self.ranges and not head:
            start, _, end = wanted.removeprefix("bytes=").partition("-")
            part = data[int(start):int(end) + 1]
            headers.append(("Content-Range", f"bytes {start}-{int(start) + len(part) - 1}/{len(data)}"))
            return self._send(206, part, headers)
        return self._send(200, data, headers, head)


@pytest.fixture(params=[(True, "json", True), (False, "html", True), (True, "html", False)], ids=["ranges", "whole", "dates"])
def served(request):
    ranges, listing, etags = request.param
    files = {"a.txt": b"0123456789", "deep/er/b c.bin": b"bee" * 100}
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, files, ranges, listing, etags))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/", files
    server.shutdown()
    server.server_close()


def open_http(url):
    return lake.open_source(url, allow_private=True, env={})


def test_list_read_and_notice_a_change(served):
    url, files = served
    source = open_http(url)
    listed = {e.path: e for e in source.entries()}
    assert sorted(listed) == sorted(files) and not source.writable
    entry = listed["a.txt"]
    assert entry.size == 10 and source.read("a.txt", entry.version, 3, 4) == b"3456"
    assert source.read("deep/er/b c.bin", listed["deep/er/b c.bin"].version, 0, 3) == b"bee"
    files["a.txt"] = b"changed!!"
    with pytest.raises(lake.SourceError) as caught:
        source.read("a.txt", entry.version, 0, 4)
    assert caught.value.reason == "changed"
    assert source.stat("nothing") is None
    for call in (lambda: source.put("a.txt", None, None), lambda: source.delete("a.txt", "v")):
        with pytest.raises(lake.SourceError) as caught:
            call()
        assert caught.value.reason == "read_only"


def test_one_file_redirects_and_refusals(served):
    url, _files = served
    assert [e.path for e in open_http(url + "a.txt").entries()] == ["a.txt"]
    for name, reason in (("moved", "unavailable"), ("secret", "denied"), ("absent", "not_found")):
        with pytest.raises(lake.SourceError) as caught:
            list(open_http(url + name).entries())
        assert caught.value.reason == reason, name


def test_an_authorization_header_stays_on_this_computer_or_uses_https():
    assert lake.open_source("http://127.0.0.1:9/x", allow_private=True, env={"AV_SOURCE_AUTHORIZATION": "t"}).headers

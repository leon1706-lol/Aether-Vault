"""A real local server: redirects, sign-ins, retries, paging and limits."""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from av_integrations.core import http as core_http
from av_integrations.core.limits import Limits
from av_plugin_sdk.errors import AuthError, Damaged, NotFound, PluginError, RateLimited, Unsupported

SIGN_IN = {"Authorization": "Bearer t0ken"}


class Handler(BaseHTTPRequestHandler):
    seen: list = []
    script: dict = {}

    def _answer(self):
        path = self.path.split("?")[0]
        Handler.seen.append((self.server.server_port, self.path, self.headers.get("Authorization")))
        steps = Handler.script[path]
        status, headers, body = steps.pop(0) if len(steps) > 1 else steps[0]
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def servers():
    Handler.seen, Handler.script = [], {}
    made = []
    for _ in range(2):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        made.append(server)
    yield [f"http://127.0.0.1:{s.server_port}" for s in made]
    for server in made:
        server.shutdown()
        server.server_close()


def client(url, **kwargs):
    waits = []
    made = core_http.Http(url, headers=kwargs.pop("headers", {}), allow_private=True, sleep=waits.append, **kwargs)
    made.waits = waits
    return made


def test_an_internal_address_needs_the_word():
    with pytest.raises(Unsupported, match="internal address"):
        core_http.Http("http://127.0.0.1:1").request("GET", "x")


def test_the_sign_in_never_follows_a_redirect_elsewhere(servers, monkeypatch):
    home, other = servers
    # loopback over plain http carries credentials; the other port is another origin
    Handler.script = {"/a": [(302, {"Location": "/b"}, b"")], "/b": [(307, {"Location": other + "/c"}, b"")],
                      "/c": [(200, {}, b"done")]}
    http = client(home, headers=SIGN_IN)
    assert http.bytes("a", 100, headers={"Authorization": "Bearer extra"}) == b"done"
    assert [seen[2] for seen in Handler.seen] == ["Bearer extra", "Bearer extra", None]


def test_redirects_are_bounded_and_a_post_is_never_moved(servers):
    home = servers[0]
    Handler.script = {"/loop": [(302, {"Location": "/loop"}, b"")]}
    with pytest.raises(Unsupported, match="redirects"):
        client(home).request("GET", "loop")
    with pytest.raises(Unsupported, match="redirects a POST"):
        client(home).request("POST", "loop")


@pytest.mark.parametrize("status,headers,error", [
    (401, {}, AuthError), (403, {}, AuthError), (404, {}, NotFound), (410, {}, NotFound), (400, {}, PluginError),
    (429, {"Retry-After": "900"}, RateLimited),
])
def test_refusals_are_typed_and_not_repeated(servers, status, headers, error):
    Handler.script = {"/x": [(status, headers, b"")]}
    http = client(servers[0])
    with pytest.raises(error):
        http.request("GET", "x")
    assert len(Handler.seen) == 1


def test_a_busy_server_is_waited_for(servers):
    Handler.script = {"/x": [(429, {"Retry-After": "2"}, b""), (503, {}, b""),
                             (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"}, b""), (200, {}, b'{"ok": 1}')]}
    http = client(servers[0])
    before = core_http.Http.retried
    assert http.json("x") == {"ok": 1} and http.waits == [2.0, 2.0, 0.0] and core_http.Http.retried - before == 3
    Handler.script = {"/y": [(502, {}, b"")]}
    with pytest.raises(RateLimited):
        client(servers[0]).request("GET", "y")


def test_a_lost_connection_is_tried_again_then_named(monkeypatch):
    http = client("http://127.0.0.1:9")

    def refuse(*args, **kwargs):
        raise requests.ConnectionError("no")

    monkeypatch.setattr(http.session, "request", refuse)
    with pytest.raises(PluginError, match="no answer"):
        http.request("GET", "x")
    assert http.waits == [1.0, 2.0, 4.0, 8.0]


def test_retry_after_reads_the_common_headers():
    assert core_http.retry_after({"Retry-After": "3"}) == 3 and core_http.retry_after({"Retry-After": "soon"}) is None
    assert core_http.retry_after({"X-RateLimit-Reset": "x", "X-RateLimit-Remaining": "0"}) is None
    assert core_http.retry_after({"X-RateLimit-Reset": "9999999999", "X-RateLimit-Remaining": "0"}) > 0
    assert core_http.retry_after({}) is None
    assert core_http.Http().url("https://x/y") == "https://x/y"


def page(items, following=None):
    headers = {"Link": f'<{following}>; rel="next"'} if following else {}
    return [(200, headers, json.dumps(items).encode())]


def test_pages_are_followed_and_never_loop(servers):
    home, other = servers
    Handler.script = {"/one": page([1], "/two"), "/two": page([2])}
    assert list(client(home).pages("one", params={"per_page": 1})) == [[1], [2]]
    Handler.script = {"/one": page([1], "/one")}
    with pytest.raises(Damaged, match="never end"):
        list(client(home).pages("one"))
    Handler.script = {"/one": page([1], other + "/two")}
    with pytest.raises(Damaged, match="another server"):
        list(client(home).pages("one"))
    Handler.script = {"/one": page([1])}
    for call in (lambda h: h.bytes("one", 1), lambda h: list(h.pages("one"))):
        with pytest.raises(Damaged):
            call(client(home, limits=Limits(json_bytes=1)))


def test_a_redirect_elsewhere_without_a_sign_in_of_its_own(servers):
    home, other = servers
    Handler.script = {"/a": [(302, {"Location": other + "/c"}, b"")], "/c": [(200, {}, b"ok")]}
    assert client(home, headers=SIGN_IN).bytes("a", 10) == b"ok"
    assert [seen[2] for seen in Handler.seen] == ["Bearer t0ken", None]


def test_a_retiring_interface_is_noted():
    core_http.DEPRECATED.clear()
    core_http._note_retiring("a.example", {})
    assert not core_http.DEPRECATED
    core_http._note_retiring("a.example", {"Deprecation": "@1800000000"})
    core_http._note_retiring("b.example", {"Sunset": "Sat, 01 Jan 2028 00:00:00 GMT"})
    assert core_http.DEPRECATED["a.example"] == "a.example says an interface in use is deprecated"
    assert core_http.DEPRECATED["b.example"].endswith("ends on Sat, 01 Jan 2028 00:00:00 GMT")
    core_http.DEPRECATED.clear()


def test_every_request_waits_for_the_pace(monkeypatch):
    taken = []

    class Pace:
        def take(self, amount):
            taken.append(amount)

    class Session:
        def request(self, method, url, **asked):
            answer = requests.Response()
            answer.status_code, answer.raw = 200, io.BytesIO(b"{}")
            return answer

    monkeypatch.setattr(core_http, "PACE", Pace())
    core_http.Http("http://127.0.0.1:9", allow_private=True, session=Session()).json("x")
    assert taken == [1]

"""lakeFS against a server answering in its shapes; a real server when AV_TEST_LAKEFS is its address
(AV_TEST_LAKEFS_KEY = access:secret)."""
import hashlib
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from av_integrations.adapters.lakefs import LakeFsSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

DATA = b"abcdefghij" * 30
MD5 = hashlib.md5(DATA).hexdigest()


def commit(key, when, parents, **extra):
    return {"id": key, "creation_date": when, "parents": parents, "committer": "ann", "message": f"message {key}",
            "meta_range_id": "r" + key, "metadata": {"k": key}, **extra}


def world():
    zero = {"id": "c0", "creation_date": 1, "parents": [], "committer": "", "message": "Repository created",
            "meta_range_id": ""}
    c1, c2 = commit("c1", 100, ["c0"]), commit("c2", 200, ["c1"])
    side, merge = commit("s1", 150, ["c1"]), commit("m1", 300, ["c2", "s1"], committer="")
    return {"branches": [{"id": "main", "commit_id": "m1"}, {"id": "side", "commit_id": "s1"}],
            "tags": [{"id": "v1", "commit_id": "c2"}],
            "logs": {"m1": [merge, c2, side, c1, zero], "s1": [side, c1, zero], "c2": [c2, c1, zero]}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        state = self.server.state
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        path = parts.path.partition("/api/v1/repositories/repo/")[2].split("/")
        if parts.path == "/api/v1/config":
            body = {"version_config": {"version": "1.89.1"}}
        elif path[0] in ("branches", "tags"):
            body = self.page(state[path[0]], query)
        elif path[-1] == "commits":
            body = self.page(state["logs"][path[1]], query)
        elif path[-1] == "ls":
            listing = state.get("listing") or [{"path": "data/a.bin", "size_bytes": len(DATA), "checksum": MD5},
                                               {"path": "data/", "size_bytes": 0},
                                               {"path": "data/multi.bin", "size_bytes": len(DATA), "checksum": MD5 + "-2"}]
            body = self.page([e for e in listing if e["path"].startswith(query.get("prefix", ""))], query)
        else:
            body = DATA
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def page(self, entries, query):
        """One entry per page, so that paging is always exercised."""
        names = self.server.state.get("offsets") or [str(n) for n in range(1, len(entries) + 1)]
        at = names.index(query["after"]) + 1 if query.get("after") in names else 0
        offset = self.server.state.get("stuck", names[at] if at < len(names) else "")
        more = at + 1 < len(entries) or "stuck" in self.server.state
        return {"results": entries[at:at + 1], "pagination": {"has_more": more, "next_offset": str(offset)}}


@pytest.fixture
def server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.state = world()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def context(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return Context(connection=Connection("l", "lakefs", base, "key:secret", {"allow_private": "true"}))


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, server):
        self.server = server

    def make_source(self, ctx):
        return LakeFsSource(context(self.server))

    def location(self):
        return "lakefs://repo"


def opened(server, location="lakefs://repo", scope=Scope()):
    source = LakeFsSource(context(server))
    return source, source.inspect(location, scope)


def test_commits_come_parents_first(server):
    source, seen = opened(server)
    revisions = list(source.revisions(Scope()))
    assert [r.id for r in revisions] == ["c1", "s1", "c2", "m1"]
    assert revisions[0].parents == () and revisions[-1].parents == ("c2", "s1") and revisions[-1].author is None
    assert seen.refs == ("heads/main", "heads/side", "tags/v1") and seen.files == 2 and seen.warnings == ()
    assert revisions[0].extra == {"k": "c1"} and revisions[0].author.name == "ann"
    assert [r.id for r in source.revisions(Scope(history=False))] == ["s1", "c2", "m1"]
    assert [r.id for r in source.revisions(Scope(since=revisions[2].time))] == ["c2", "m1"]
    assert [r.id for r in source.revisions(Scope(), after="s1")] == ["c2", "m1"]
    files = {i.path: i for i in source.files("c1")}
    assert files["data/a.bin"].hashes == {"md5": MD5} and files["data/multi.bin"].hashes == {}
    assert source.open(files["data/a.bin"]).read() == DATA and source.open(files["data/a.bin"], 3).read() == DATA[3:]


def test_one_ref_and_a_prefix(server):
    source, seen = opened(server, "lakefs://repo/side/data/multi")
    assert seen.refs == ("heads/side",) and seen.files == 1 and [w.code for w in seen.warnings] == ["prefix"]
    with pytest.raises(NotFound, match="no branch or tag"):
        opened(server, "lakefs://repo/gone")


def test_what_is_refused(server):
    with pytest.raises(NotFound, match="not a lakefs"):
        LakeFsSource(context(server)).inspect("s3://x", Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(LakeFsSource(context(server)).files("c1"))
    with pytest.raises(NotFound, match="needs a connection"):
        LakeFsSource().inspect("lakefs://repo", Scope())
    assert LakeFsSource().detect("nothing") is None
    server.state["listing"] = [{"path": "../up", "size_bytes": 1}]
    with pytest.raises(Damaged, match="not a usable file name"):
        opened(server)
    server.state = world()
    server.state["stuck"] = ""
    with pytest.raises(Damaged, match="never end"):
        opened(server)
    server.state = world()
    server.state["logs"]["m1"] = [commit("x", 1, ["y"]), commit("y", 2, ["x"])]
    server.state["branches"] = [{"id": "main", "commit_id": "m1"}]
    server.state["tags"] = []
    with pytest.raises(Damaged, match="circle"):
        opened(server)


def test_too_many_entries(server, monkeypatch):
    monkeypatch.setattr("av_integrations.adapters.lakefs._MAX", 1)
    with pytest.raises(Damaged, match="more than"):
        opened(server)


def test_against_a_real_server():
    url, key = os.environ.get("AV_TEST_LAKEFS"), os.environ.get("AV_TEST_LAKEFS_KEY", "")
    if not url:
        pytest.skip("AV_TEST_LAKEFS is not set")
    auth, api = tuple(key.split(":", 1)), url.rstrip("/") + "/api/v1"
    repo = "av" + uuid.uuid4().hex[:10]

    def call(method, path, **kwargs):
        answer = requests.request(method, api + path, auth=auth, timeout=30, **kwargs)
        assert answer.ok, answer.text
        return answer

    def put(branch, path, data, message):
        call("POST", f"/repositories/{repo}/branches/{branch}/objects", params={"path": path}, files={"content": data})
        return call("POST", f"/repositories/{repo}/branches/{branch}/commits",
                    json={"message": message, "metadata": {"step": message}}).json()["id"]

    call("POST", "/repositories", json={"name": repo, "storage_namespace": f"local://{repo}", "default_branch": "main"})
    first = put("main", "data/a.txt", b"one", "first")
    call("POST", f"/repositories/{repo}/branches", json={"name": "side", "source": "main"})
    on_side = put("side", "data/b c.txt", b"side", "side")
    second = put("main", "data/a.txt", b"two", "second")
    merged = call("POST", f"/repositories/{repo}/refs/side/merge/main", json={}).json()["reference"]
    call("POST", f"/repositories/{repo}/tags", json={"id": "v1", "ref": first})

    source = LakeFsSource(Context(connection=Connection("l", "lakefs", url, key, {"allow_private": "true"})))
    seen = source.inspect(f"lakefs://{repo}", Scope())
    revisions = {r.id: r for r in source.revisions(Scope())}
    order = list(revisions)
    assert set(order) == {first, on_side, second, merged} and order[0] == first and order[-1] == merged
    assert set(revisions[merged].parents) == {second, on_side} and revisions[first].parents == ()
    assert seen.refs == ("heads/main", "heads/side", "tags/v1") and revisions[first].extra["step"] == "first"
    files = {i.path: i for i in source.files(merged)}
    assert set(files) == {"data/a.txt", "data/b c.txt"}
    for item, expected in ((files["data/a.txt"], b"two"), (files["data/b c.txt"], b"side")):
        assert source.open(item).read() == expected and source.open(item, 1).read() == expected[1:]
        assert item.hashes == {"md5": hashlib.md5(expected).hexdigest()}


def test_the_servers_version_is_recorded(server, monkeypatch):
    source, seen = opened(server)
    assert seen.version == ""  # this stand-in does not say
    monkeypatch.setattr(source._client().__class__, "json",
                        lambda self, path, **kwargs: {"version_config": {"version": "1.89.1"}})
    assert source._version() == "1.89.1"


def test_offsets_in_no_order_are_followed(server):
    """A commit log's next offset is a commit id, and ids are not sorted."""
    server.state["offsets"] = ["f9", "a1", "c3", "10", "9", "b2", "e8", "d7"]
    source, seen = opened(server)
    assert [r.id for r in source.revisions(Scope())] == ["c1", "s1", "c2", "m1"] and seen.files == 2

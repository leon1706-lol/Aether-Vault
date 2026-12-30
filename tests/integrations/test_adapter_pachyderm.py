"""Pachyderm against a stand-in gateway that answers as the .proto files describe."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from av_integrations import adapters
from av_integrations.adapters import pachyderm
from av_integrations.core.http import Http
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

FILES = {"c1": {"/a.txt": b"one"}, "c2": {"/a.txt": b"one", "/d/b.bin": bytes(range(200))}, "c3": {"/a.txt": b"three"}}


def commit(number, parent="", finished=True, **more):
    info = {"commit": {"id": f"c{number}"}, "started": f"2026-01-0{number}T00:00:00Z", "description": f"step {number}"}
    if parent:
        info["parentCommit"] = {"id": parent}
    if finished:
        info["finished"] = f"2026-01-0{number}T01:00:00Z"
    return {**info, **more}


def answers():
    return {
        "ListBranch": [{"branch": {"name": "master"}, "head": {"id": "c2"}},
                       {"branch": {"name": "other"}, "head": {"id": "c3"}}],
        "ListCommit": [commit(3, "c1"), commit(2, "c1", directProvenance=[{"repo": {"name": "raw"}, "id": "r1"}]),
                       commit(4, "c2", finished=False), commit(1, "gone")],
        "ListPipeline": [{"pipeline": {"name": "else"}}, {"pipeline": {"name": "images"}, "version": "1"}],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = self.path.rsplit("/", 1)[1]
        self.server.seen.append((method, body, self.headers.get("authn-token")))
        if method == "WalkFile":
            files = FILES[body["file"]["commit"]["id"]]
            found = [{"file": {"path": "/d/"}, "fileType": "DIR"}] + [
                {"file": {"path": path}, "fileType": "FILE", "sizeBytes": str(len(data))} for path, data in files.items()]
        elif method == "GetFile":
            data = FILES[body["file"]["commit"]["id"]][body["file"]["path"]][int(body.get("offset", 0)):]
            found = [base64.b64encode(data[i:i + 7]).decode() for i in range(0, len(data), 7)]
        else:
            found = self.server.answers.get(method)
        if found is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        text = "".join(json.dumps({"result": entry}) + "\n\n" for entry in found).encode()
        text = self.server.raw.get(method, text)
        self.send_response(200)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


@pytest.fixture
def server():
    made = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    made.answers, made.raw, made.seen = answers(), {}, []
    threading.Thread(target=made.serve_forever, daemon=True).start()
    made.url = f"http://127.0.0.1:{made.server_address[1]}"
    yield made
    made.shutdown()
    made.server_close()


def connected(server, secret="tok"):
    return adapters.create("pachyderm", Context(connection=Connection(
        "p", "pachyderm", server.url, secret, {"allow_private": "true"})))


def read(source, item, offset=0):
    with source.open(item, offset) as handle:
        return handle.read()


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def stand_in(self, server):
        self.server = server

    def make_source(self, context):
        context.http = Http(self.server.url, allow_private=True)
        return adapters.create("pachyderm", context)

    def location(self):
        return "pachyderm://images"


def test_history_files_provenance_and_pipeline(server):
    source = connected(server)
    seen = source.inspect("pachyderm://images", Scope())
    assert (seen.revisions, seen.refs, seen.warnings) == (3, ("heads/master", "heads/other"), ())
    first, second, third = source.revisions(Scope())
    assert (first.id, first.parents, first.message, first.time) == ("c1", (), "step 1", "2026-01-01T01:00:00Z")
    assert second.parents == third.parents == ("c1",)
    assert second.extra["provenance"] == ["raw@r1"]
    assert [i.path for i in source.files("c1")] == ["a.txt"]
    listed = {i.path: i for i in source.files("c2")}
    assert set(listed) == {"a.txt", "d/b.bin", ".pachyderm/pipeline.json"}
    assert read(source, listed["d/b.bin"]) == bytes(range(200))
    assert read(source, listed["d/b.bin"], 150) == bytes(range(150, 200))
    assert json.loads(read(source, listed[".pachyderm/pipeline.json"]))["version"] == "1"
    assert {token for _, _, token in server.seen} == {"tok"}
    assert server.seen[1][1]["repo"]["project"] == {"name": "default"}


def test_one_branch_tips_since_and_resume(server):
    source = connected(server, "")
    source.inspect("pachyderm://team/images@other", Scope())
    assert [r.id for r in source.revisions(Scope())] == ["c1", "c3"]
    assert [r.id for r in source.revisions(Scope(history=False))] == ["c3"]
    assert [r.id for r in source.revisions(Scope(), after="c1")] == ["c3"]
    assert [r.id for r in source.revisions(Scope(since="2026-01-02"))] == ["c3"]
    assert server.seen[0][2] is None
    with pytest.raises(NotFound, match="no branch"):
        source.inspect("pachyderm://images@none", Scope())


def test_no_pipeline_and_pipelines_that_cannot_be_read(server):
    server.answers["ListPipeline"] = []
    source = connected(server)
    assert source.inspect("pachyderm://images", Scope()).files == 2
    server.answers["ListPipeline"] = None
    assert [w.code for w in source.inspect("pachyderm://images", Scope()).warnings] == ["pipelines"]


def test_bad_answers(server, monkeypatch):
    source = connected(server)
    server.raw["ListBranch"] = b'{"error": {"code": 7}}\n'
    with pytest.raises(PluginError, match="ListBranch failed"):
        source.inspect("pachyderm://images", Scope())
    del server.raw["ListBranch"]
    server.answers["ListCommit"] = [commit(1, "c2"), commit(2, "c1")]
    with pytest.raises(Damaged, match="circle"):
        source.inspect("pachyderm://images", Scope())
    server.answers = answers()
    for name, value, message in (("_MAX", 1, "more than"), ("_LINE", 10, "too long")):
        monkeypatch.setattr(pachyderm, name, value)
        with pytest.raises(Damaged, match=message):
            source.inspect("pachyderm://images", Scope())
        monkeypatch.undo()
    source.inspect("pachyderm://images", Scope())
    item = next(iter(source.files("c1")))
    server.raw["GetFile"] = b'{"result": "%%%"}\n'
    with pytest.raises(Damaged, match="base64"):
        read(source, item)
    server.raw["WalkFile"] = json.dumps({"result": {"file": {"path": "/../x"}, "fileType": "FILE"}}).encode()
    with pytest.raises(Damaged, match="usable"):
        list(source.files("c1"))


def test_addresses_and_what_is_not_there(server):
    source = adapters.create("pachyderm")
    assert source.detect("pachyderm://a/b@c") and source.detect("lakefs://x") is None
    with pytest.raises(NotFound, match="not a pachyderm"):
        source.inspect("x", Scope())
    with pytest.raises(NotFound, match="no Pachyderm repository"):
        list(source.files("c1"))
    with pytest.raises(NotFound, match="needs a connection"):
        source.inspect("pachyderm://images", Scope())
    for key in ("other:x", "pipeline:"):
        with pytest.raises(NotFound):
            source.open(FileItem("x", 0, key=key))

"""ClearML against a stand-in that answers as a real server did, and against a real server when AV_TEST_CLEARML names it
(`url access-key:secret-key files-url`)."""
import base64
import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from av_integrations import adapters
from av_integrations.adapters import clearml, cloudml
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

TABLE, WEIGHTS = b"a,b\n1,2\n", b"weights-v1"


def answers(url):
    return {
        "projects.get_all": {"projects": [{"id": "p1", "name": "vision/cats"}, {"id": "p2", "name": "vision"}]},
        "models.get_all": {"models": [
            {"id": "model-one", "name": "catnet", "task": "t1", "project": "p1", "uri": f"{url}/f/model.bin"},
            {"id": "loose-one", "name": "uploaded", "project": "p1", "uri": "s3://bucket/w.pt", "framework": "PyTorch",
             "tags": ["v1"], "created": "2026-01-01T00:00:00Z"},
            {"id": "other-one", "name": "elsewhere", "project": "p9"}]},
        "tasks.get_all": {"tasks": [
            {"id": "t1", "name": "base", "project": "p1", "status": "Completed", "started": "2026-01-01T00:00:00Z",
             "completed": "2026-01-01T01:00:00Z", "tags": ["keep"], "type": "training",
             "hyperparams": {"General": {"lr": {"value": "0.1"}}}, "configuration": {"net": {"value": "x: 1"}},
             "script": {"version_num": "abc", "repository": "git@x", "branch": "main"},
             "execution": {"artifacts": [
                 {"key": "table", "uri": f"{url}/f/table.csv", "content_size": 8,
                  "hash": hashlib.sha256(TABLE).hexdigest()},
                 {"key": "remote", "uri": "https://other.example/x.bin", "content_size": 3},
                 {"key": "none"}]}},
            {"id": "t2", "name": "child", "project": "p2", "status": "created", "parent": "t1",
             "created": "2026-01-02T00:00:00Z"}]},
        "events": [{"metric": "loss", "variant": "train", "iter": 0, "value": 1.0, "timestamp": 1767225600000},
                   {"metric": "loss", "variant": "train", "iter": 1, "value": 0.5},
                   {"metric": "bad", "variant": "x", "iter": 0, "value": None}],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200, headers=()):
        self.send_response(status)
        for name, value in headers or (("Content-Length", str(len(data))),):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.server.seen.append((self.command, self.path, self.headers.get("Authorization")))
        data = {"/f/table.csv": TABLE, "/f/model.bin": WEIGHTS}.get(self.path)
        if data is None:
            return self.send(b"", 404)
        if self.command == "HEAD" and self.server.mute:
            return self.send(b"", 200, (("X-Nothing", "1"),))
        start = int(self.headers.get("Range", "bytes=0-")[6:-1])
        self.send(data[start:], 206 if start else 200)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name, state = self.path.strip("/"), self.server
        state.seen.append(("POST", name, self.headers.get("Authorization")))
        if name == "auth.login":
            data = {"token": state.token}
        elif name == "events.get_task_events":
            events = state.answers["events"] if body["task"] == "t1" else []
            start = int(body.get("scroll_id") or 0)
            data = {"events": events[start:start + 2], "scroll_id": str(start + 2) if state.scroll else ""}
        else:
            found = state.answers[name]
            field, rows = next(iter(found.items()))
            if body.get("project"):
                rows = [r for r in rows if r.get("project") in body["project"]]
            first = body["page"] * body["page_size"] if not state.stuck else 0
            data = {field: rows[first:first + body["page_size"]]}
        code = 400 if name in state.broken else 200
        self.send(json.dumps({"meta": {"result_code": code, "result_msg": "no such thing"}, "data": data}).encode())


@pytest.fixture
def server():
    made = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    made.url = f"http://127.0.0.1:{made.server_address[1]}"
    made.answers, made.seen, made.broken = answers(made.url), [], set()
    made.token, made.scroll, made.mute, made.stuck = "tok", True, False, False
    threading.Thread(target=made.serve_forever, daemon=True).start()
    yield made
    made.shutdown()
    made.server_close()


@pytest.fixture(autouse=True)
def bucket(monkeypatch):
    """No test reaches a real bucket; what was asked for is kept."""
    asked = []

    def tree(address, context):
        asked.append((address, context.connection.secret))
        raise NotFound(address)

    monkeypatch.setattr(cloudml, "Tree", tree)
    return asked


def connection(url, secret="key:secret", files=None):
    return Connection("c", "clearml", url, secret, {"allow_private": "true", "files_url": files or url})


def connected(server):
    return adapters.create("clearml", Context(connection=connection(server.url)))


def read(source, item, offset=0):
    with source.open(item, offset) as handle:
        return handle.read()


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def stand_in(self, server):
        self.server = server
        del server.answers["tasks.get_all"]["tasks"][0]["execution"]["artifacts"][1:]

    def make_source(self, context):
        context.connection = connection(self.server.url)
        return adapters.create("clearml", context)

    def location(self):
        return "clearml://vision/cats"


def test_tasks_models_scalars_and_files(server, bucket):
    source = connected(server)
    seen = source.inspect("clearml://", Scope())
    assert (seen.runs, seen.details["experiments"]) == (4, ["", "vision", "vision/cats"])
    assert {w.code for w in seen.warnings} == {"not-reachable"}
    base, child, loose, other = source.runs(Scope())
    assert (base.status, base.params, base.tags, base.commit) == ("completed", {"General/lr": "0.1"}, {"keep": "true"}, "abc")
    assert base.extra["configuration"] == {"net": "x: 1"} and base.extra["repository"] == "git@x"
    assert base.extra["models"] == ["model-one"] and base.extra["unplotted"] == {"bad/x": 1}
    assert [p.value for p in base.metrics[0].points] == [1.0, 0.5] and base.metrics[0].points[0].time
    table, remote, model = base.artifacts
    assert (table.path, read(source, table), read(source, table, 4)) == ("artifacts/table/table.csv", TABLE, TABLE[4:])
    assert remote.reference == "https://other.example/x.bin"
    assert (model.path, model.size, read(source, model)) == ("models/catnet-model-on/model.bin", 10, WEIGHTS)
    assert child.parent == "t1" and child.experiment == "vision"
    assert loose.id == "model:loose-one" and loose.artifacts[0].reference == "s3://bucket/w.pt" and other.artifacts == ()
    basic = "Basic " + base64.b64encode(b"key:secret").decode()
    assert server.seen[0] == ("POST", "auth.login", basic)
    assert {who for _, _, who in server.seen[1:]} == {"Bearer tok"}
    assert bucket and {secret for _, secret in bucket} == {""}


def test_one_project_and_its_children(server):
    source = connected(server)
    source.inspect("clearml://vision/cats", Scope())
    assert [r.name for r in source.runs(Scope())] == ["base", "uploaded"]
    source.inspect("clearml://vision", Scope())
    assert [r.name for r in source.runs(Scope())] == ["base", "child", "uploaded"]
    with pytest.raises(NotFound, match="no project"):
        source.inspect("clearml://nothing", Scope())


def test_paging_and_a_server_without_scroll_ids(server, monkeypatch):
    monkeypatch.setattr(clearml, "_PAGE", 1)
    server.scroll = False
    source = connected(server)
    assert source.inspect("clearml://", Scope()).runs == 4
    assert len(list(source.runs(Scope()))[0].metrics[0].points) == 2
    server.stuck = True
    with pytest.raises(Damaged, match="repeat"):
        source.inspect("clearml://", Scope())


def test_limits(server, monkeypatch):
    source = connected(server)
    source._open_location("clearml://")
    monkeypatch.setattr(clearml, "_MAX", 1)
    with pytest.raises(Damaged, match="scalar values"):
        source._scalars("t1")
    monkeypatch.setattr(clearml, "_PAGE", 1)
    with pytest.raises(Damaged, match="more than 1"):
        list(source._all("projects.get_all", "projects"))


def test_refusals(server):
    source = connected(server)
    server.broken = {"auth.login"}
    with pytest.raises(PluginError, match="no such thing"):
        source.inspect("clearml://", Scope())
    server.broken, server.token = set(), ""
    with pytest.raises(Damaged, match="no token"):
        source.inspect("clearml://", Scope())
    with pytest.raises(PluginError, match="failed"):
        source._data("x", [])


def test_a_file_that_is_gone_or_has_no_size(server):
    server.answers["models.get_all"]["models"][0]["uri"] = f"{server.url}/f/gone.bin"
    source = connected(server)
    source.inspect("clearml://vision/cats", Scope())
    assert list(source.runs(Scope()))[0].artifacts[-1].reference.endswith("gone.bin")
    server.answers["models.get_all"]["models"][0]["uri"] = f"{server.url}/f/model.bin"
    server.mute = True
    with pytest.raises(Damaged, match="how large"):
        source.inspect("clearml://vision/cats", Scope())


def test_a_name_that_leads_out_is_refused(server):
    server.answers["tasks.get_all"]["tasks"][0]["execution"]["artifacts"][0]["uri"] = f"{server.url}/f/%2e%2e"
    with pytest.raises(Damaged, match="not usable"):
        connected(server).inspect("clearml://vision/cats", Scope())


def test_addresses_connections_and_the_files_server(server):
    source = adapters.create("clearml")
    assert source.detect("clearml://x") and source.detect("x") is None
    with pytest.raises(NotFound, match="not a clearml"):
        source.inspect("x", Scope())
    for context in (Context(), Context(connection=connection(server.url, "nocolon"))):
        with pytest.raises(NotFound, match="needs a connection"):
            adapters.create("clearml", context).inspect("clearml://", Scope())
    assert clearml.files_server("https://api.clear.ml") == "https://files.clear.ml"
    assert clearml.files_server("http://host:8008") == "http://host:8081"
    with pytest.raises(NotFound):
        source.cloud = clearml.CloudFiles()
        source.open(FileItem("x", 0, key="document:x"))


@pytest.mark.skipif(not os.environ.get("AV_TEST_CLEARML"), reason="no real ClearML server")
def test_a_real_server():
    url, secret, files = os.environ["AV_TEST_CLEARML"].split()
    source = adapters.create("clearml", Context(connection=connection(url, secret, files)))
    assert source.inspect("clearml://", Scope()).runs
    for run in source.runs(Scope()):
        for item in run.artifacts:
            if not item.reference:
                data = read(source, item)
                assert len(data) == item.size
                assert item.hashes.get("sha256", hashlib.sha256(data).hexdigest()) == hashlib.sha256(data).hexdigest()

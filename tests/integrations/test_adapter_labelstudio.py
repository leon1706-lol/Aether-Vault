"""Label Studio against a server answering in its shapes and from a JSON export; a real server when AV_TEST_LABELSTUDIO
is its address (AV_TEST_LABELSTUDIO_TOKEN)."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from av_integrations import adapters
from av_integrations.adapters import labelstudio
from av_integrations.adapters.labelstudio import LabelStudioSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

DATA = b"picture-bytes"


def task(number, image, labels=("cat",), **data):
    return {"id": number, "data": {"image": image, **data}, "updated_at": f"2026-01-0{number}T00:00:00Z",
            "annotations": [{"result": [{"value": {"choices": list(labels)}}, {"value": {"x": 1.5, "points": [[0, 1]]}}]}]}


def world():
    tasks = [task(1, "/data/upload/1/ab-one.png", note="text", n=3), task(2, "https://example.org/x.png", ("dog", "cat")),
             task(3, "/data/upload/1/ab-one.png"), task(4, "/data/local-files/?d=pics%2Ftwo.png"), task(5, "/data/upload/1/gone.png")]
    return {"projects": [{"id": 1, "title": "My pets!", "label_config": "<View/>", "created_at": "2025-01-01T00:00:00Z"},
                         {"id": 2, "title": "!!", "created_at": "2025-01-02T00:00:00Z"}],
            "tasks": {1: tasks, 2: []},
            "files": {"/data/upload/1/ab-one.png": DATA, "/data/local-files/?d=pics%2Ftwo.png": DATA}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200, headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.server.seen.append(self.path)
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send({"access": "short-lived"})

    def do_GET(self):
        state, parts = self.server.state, urlsplit(self.path)
        self.server.seen.append(self.headers.get("Authorization", ""))
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        path = parts.path
        if path == "/api/projects/":
            at = int(query["page"]) - 1
            rows = state["projects"][at:at + 1]
            return self.send({"count": len(state["projects"]), "results": rows,
                              "next": "x" if at + 1 < len(state["projects"]) else None})
        if path.endswith("/export"):
            return self.send(state["tasks"][int(path.split("/")[3])])
        if path.startswith("/api/projects/"):
            number = int(path.split("/")[3])
            return self.send(next(p for p in state["projects"] if p["id"] == number))
        data = state["files"].get(self.path)
        if data is None:
            return self.send(b"", 404)
        asked = self.headers.get("Range")
        if asked and not state.get("no_ranges"):
            start, _, end = asked.removeprefix("bytes=").partition("-")
            piece = data[int(start):int(end) + 1 if end else len(data)]
            return self.send(piece, 206, [("Content-Range", f"bytes {start}-{int(start) + len(piece) - 1}/{len(data)}")])
        self.send(data)


@pytest.fixture
def server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.state, server.seen = world(), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def context(server, secret="token"):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return Context(connection=Connection("ls", "labelstudio", base, secret, {"allow_private": "true"}))


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, server):
        self.server = server

    def make_source(self, ctx):
        return LabelStudioSource(context(self.server))

    def location(self):
        return "labelstudio://"


def opened(server, location="labelstudio://", scope=Scope(), secret="token"):
    source = LabelStudioSource(context(server, secret))
    return source, source.inspect(location, scope)


def test_projects_with_their_labels_and_files(server):
    source, seen = opened(server)
    first, second = source.revisions(Scope())
    assert first.refs == ("tags/My-pets",) and second.refs == ("tags/project",)
    assert first.extra == {"tasks": 5, "labels": {"cat": 5, "dog": 1}, "label_config": "<View/>"}
    assert first.time == "2026-01-05T00:00:00Z" and second.time == "2025-01-02T00:00:00Z"
    files = {i.path: i for i in source.files(first.id)}
    assert set(files) == {"projects/1/tasks.json", "projects/1/project.json", "projects/1/files/1/ab-one.png",
                          "projects/1/files/pics/two.png"}
    assert sorted(w.code for w in seen.warnings) == ["files-missing", "outside-files"]
    assert source.open(files["projects/1/files/1/ab-one.png"], 3).read() == DATA[3:]
    assert json.loads(source.open(files["projects/1/tasks.json"]).read())[1]["id"] == 2
    assert "Token token" in server.seen
    assert [r.id for r in source.revisions(Scope(), after=first.id)] == [second.id]
    assert [r.id for r in source.revisions(Scope(select=("My*",)))] == [first.id]
    assert [r.id for r in source.revisions(Scope(since="2026-01-01"))] == [first.id]


def test_one_project_and_a_changed_one_is_a_new_revision(server):
    source, seen = opened(server, "labelstudio://2")
    assert seen.revisions == 1 and seen.files == 2
    before = next(source.revisions(Scope())).id
    server.state["tasks"][2] = [task(1, "text only")]
    assert next(opened(server, "labelstudio://2")[0].revisions(Scope())).id != before


def test_personal_access_token_and_a_server_without_ranges(server):
    server.state["no_ranges"] = True
    source, _ = opened(server, "labelstudio://1", secret="eyJa.b.c")
    assert "/api/token/refresh" in server.seen and "Bearer short-lived" in server.seen
    sizes = {i.path: i.size for i in source.files(next(source.revisions(Scope())).id)}
    assert sizes["projects/1/files/1/ab-one.png"] == len(DATA)


def test_an_export_file(tmp_path):
    export = tmp_path / "pets.json"
    export.write_text(json.dumps(world()["tasks"][1]), encoding="utf-8")
    source = adapters.create("labelstudio")
    assert source.detect(str(export)).platform == "labelstudio"
    seen = source.inspect(str(export), Scope())
    assert seen.files == 1 and [w.code for w in seen.warnings] == ["outside-files"]
    [revision] = source.revisions(Scope())
    assert revision.id.startswith("export-") and revision.refs == ("tags/pets",)
    [item] = source.files(revision.id)
    assert source.open(item).read() == export.read_bytes()
    assert LabelStudioSource().detect("labelstudio://3").needs_auth


@pytest.mark.parametrize("content", ["{", "[]", "{}", '[{"data": {}}]'])
def test_other_json_is_not_an_export(tmp_path, content):
    path = tmp_path / "x.json"
    path.write_text(content, encoding="utf-8")
    assert LabelStudioSource().detect(str(path)) is None
    with pytest.raises(NotFound, match="not a Label Studio"):
        LabelStudioSource().inspect(str(path), Scope())


def test_what_is_refused(server, tmp_path, monkeypatch):
    with pytest.raises(NotFound, match="needs a connection"):
        LabelStudioSource().inspect("labelstudio://", Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(LabelStudioSource().revisions(Scope()))
    source, _ = opened(server)
    with pytest.raises(NotFound, match="is not there"):
        list(source.files("nope"))
    with pytest.raises(KeyError):
        source.open(FileItem("unknown", 1, key="bytes:"))
    server.state["tasks"][1] = [task(1, "/data/upload/../../etc/passwd")]
    with pytest.raises(Damaged, match="not a usable name"):
        opened(server)
    monkeypatch.setattr(labelstudio, "_EXPORT_LIMIT", 1)
    export = tmp_path / "big.json"
    export.write_text(json.dumps([task(1, "x")]), encoding="utf-8")
    assert LabelStudioSource().detect(str(export)) is None


def test_against_a_real_server():
    url, token = os.environ.get("AV_TEST_LABELSTUDIO"), os.environ.get("AV_TEST_LABELSTUDIO_TOKEN", "")
    if not url:
        pytest.skip("AV_TEST_LABELSTUDIO is not set")
    headers = {"Authorization": f"Token {token}"}

    def call(method, path, **kwargs):
        answer = requests.request(method, url + path, headers=headers, timeout=60, **kwargs)
        assert answer.ok, answer.text
        return answer

    config = ('<View><Image name="img" value="$image"/><Choices name="c" toName="img">'
              '<Choice value="cat"/><Choice value="dog"/></Choices></View>')
    project = call("POST", "/api/projects/", json={"title": "av test", "label_config": config}).json()["id"]
    try:
        call("POST", f"/api/projects/{project}/import", files={"file": ("one.png", DATA)})
        task_id = call("GET", "/api/tasks/", params={"project": project, "page_size": 1}).json()["tasks"][0]["id"]
        call("POST", f"/api/tasks/{task_id}/annotations/",
             json={"result": [{"from_name": "c", "to_name": "img", "type": "choices", "value": {"choices": ["cat"]}}]})
        source = LabelStudioSource(Context(connection=Connection("ls", "labelstudio", url, token, {"allow_private": "true"})))
        seen = source.inspect(f"labelstudio://{project}", Scope())
        [revision] = source.revisions(Scope())
        assert seen.warnings == () and revision.extra["labels"] == {"cat": 1} and revision.refs == ("tags/av-test",)
        files = {i.path: i for i in source.files(revision.id)}
        [upload] = [i for p, i in files.items() if "/files/" in p]
        assert source.open(upload).read() == DATA and source.open(upload, 4).read() == DATA[4:] and upload.size == len(DATA)
        everything = source.inspect("labelstudio://", Scope())
        assert everything.revisions >= 1
    finally:
        call("DELETE", f"/api/projects/{project}/")


def test_the_servers_version_is_recorded(server):
    assert opened(server)[1].version == ""
    server.state["files"]["/api/version"] = b'{"release": "1.23.0"}'
    assert opened(server)[1].version == "1.23.0"

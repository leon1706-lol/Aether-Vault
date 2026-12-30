"""CVAT backups laid out as `cvat/apps/engine/backup.py` writes them, from disk and from a stand-in server."""
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from av_integrations import adapters
from av_integrations.adapters import cvat
from av_integrations.adapters.cvat import CvatSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound, PluginError
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

IMAGE = b"picture" * 10


def archive(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as made:
        for name, data in members.items():
            made.writestr(zipfile.ZipInfo(name, (2026, 1, 2, 3, 4, 5)),
                          data if isinstance(data, bytes) else json.dumps(data))
    return buffer.getvalue()


def task(prefix=""):
    return {f"{prefix}task.json": {"name": "cats", "status": "annotation", "subset": "Train",
                                   "labels": [{"name": "cat"}], "jobs": [{"status": "completed"}]},
            f"{prefix}annotations.json": [{"shapes": [{}, {}], "tags": [{}], "tracks": []}],
            f"{prefix}data/a.jpg": IMAGE}


PROJECT = {"project.json": {"name": "My pets!", "status": "annotation", "labels": [{"name": "cat"}]},
           **task("task_0/"), "task_1/task.json": {"name": "dogs"}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.server.seen.append(("POST", self.path, self.headers.get("Authorization")))
        kind, number = self.path.split("/")[2:4]
        self.send({"rq_id": f"export:{kind}:{number}"}, 202)

    def do_GET(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        path, state = parts.path, self.server.state
        self.server.seen.append(("GET", self.path, self.headers.get("Authorization")))
        if path == "/api/projects":
            return self.send({"results": [{"id": 3}], "next": None})
        if path == "/api/tasks":
            if "tasks" in state:
                return self.send({"results": state["tasks"], "next": None})
            if query["page"] == "1":
                return self.send({"results": [{"id": 1, "project_id": 3}], "next": "x"})
            return self.send({"results": [{"id": 7, "project_id": None}], "next": None})
        if path.startswith("/api/requests/"):
            status = state["status"].pop(0) if state["status"] else "finished"
            kind, number = path.rsplit("/", 1)[1].split("%3A")[1:]
            return self.send({"status": status, "message": "broke",
                              "result_url": f"/api/{kind}/{number}/backup/download?rq_id=x" if status == "finished" else None})
        self.send(archive(PROJECT if path.startswith("/api/projects/") else task()))


@pytest.fixture
def server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.seen, server.state = [], {"status": []}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def context(server, temporary, **kwargs):
    url = f"http://127.0.0.1:{server.server_address[1]}"
    return Context(connection=Connection("c", "cvat", url, "token", {"allow_private": "true"}), temporary=temporary,
                   sleep=lambda seconds: None, **kwargs)


@pytest.fixture
def backup(tmp_path):
    path = tmp_path / "project.zip"
    path.write_bytes(archive(PROJECT))
    return path


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, backup):
        self.where = str(backup)

    def make_source(self, ctx):
        return CvatSource(ctx)

    def location(self):
        return self.where


def test_a_project_backup_file(backup):
    source = CvatSource()
    seen = source.inspect(str(backup), Scope())
    assert seen.revisions == 1 and seen.files == 5 and seen.refs == ("heads/My-pets",)
    [revision] = source.revisions(Scope())
    assert revision.time == "2026-01-02T03:04:04Z" and revision.message == "CVAT project My pets!"
    cats, dogs = revision.extra["tasks"]
    assert cats == {"name": "cats", "status": "annotation", "subset": "Train", "jobs": ["completed"], "shapes": 2,
                    "tags": 1, "tracks": 0}
    assert dogs["shapes"] == 0 and revision.extra["labels"] == ["cat"]
    files = {i.path: i for i in source.files(revision.id)}
    assert source.open(files["task_0/data/a.jpg"]).read() == IMAGE
    assert source.open(files["task_0/data/a.jpg"], 7).read() == IMAGE[7:]
    assert source.open(files["task_0/data/a.jpg"], 500).read() == b""
    assert list(source.revisions(Scope(since="2027-01-01"))) == []
    assert list(source.revisions(Scope(select=("nope",)))) == []
    assert list(source.revisions(Scope(), after=revision.id)) == []


def test_a_task_backup_and_the_same_files_give_the_same_revision(tmp_path):
    path = tmp_path / "t.zip"
    path.write_bytes(archive(task()))
    source = CvatSource()
    source.inspect(str(path), Scope())
    [first] = source.revisions(Scope())
    assert first.extra["kind"] == "task" and first.extra["tasks"][0]["shapes"] == 2
    path.write_bytes(archive(task()))
    again = CvatSource()
    again.inspect(str(path), Scope())
    assert [r.id for r in again.revisions(Scope())] == [first.id]


def test_a_server_is_asked_for_backups(server, tmp_path):
    server.state["status"] = ["queued", "started"]
    source = CvatSource(context(server, tmp_path / "work"))
    seen = source.inspect("cvat://", Scope())
    assert seen.revisions == 2
    project, standalone = source.revisions(Scope())
    assert project.id.startswith("project-3@") and standalone.id.startswith("task-7@")
    assert [m for m, p, _ in server.seen if m == "POST"] == ["POST", "POST"]
    assert all(a == "Bearer token" for _, _, a in server.seen)
    item = [i for i in source.files(standalone.id) if i.path == "task-7/data/a.jpg"][0]
    assert source.open(item).read() == IMAGE
    source.close()
    assert not (tmp_path / "work" / "cvat").exists()
    one = CvatSource(context(server, tmp_path / "w2"))
    assert one.inspect("cvat://tasks/7", Scope()).revisions == 1


def test_a_backup_that_fails_or_never_ends(server, tmp_path, monkeypatch):
    server.state["status"] = ["failed"]
    with pytest.raises(PluginError, match="broke"):
        CvatSource(context(server, tmp_path)).inspect("cvat://tasks/1", Scope())
    monkeypatch.setattr(cvat, "_WAIT", 2)
    server.state["status"] = ["queued"] * 10
    with pytest.raises(PluginError, match="within an hour"):
        CvatSource(context(server, tmp_path)).inspect("cvat://tasks/1", Scope())


def _write(tmp_path, members):
    path = tmp_path / "x.zip"
    path.write_bytes(archive(members))
    return path


def test_limits_and_odd_backups(server, tmp_path, monkeypatch):
    with pytest.raises(Damaged, match="not a usable CVAT backup"):
        CvatSource().inspect(str(_write(tmp_path, {"task.json": [1]})), Scope())
    source = CvatSource()
    source.inspect(str(_write(tmp_path, {"task.json": {}, "folder/": b""})), Scope())
    assert source.inspect(str(_write(tmp_path, {"task.json": {}})), Scope()).files == 1
    monkeypatch.setattr(cvat, "_MAX", 1)
    with pytest.raises(Damaged, match="more than 1 files"):
        CvatSource().inspect(str(_write(tmp_path, {"task.json": {}, "a": b""})), Scope())
    with pytest.raises(Damaged, match="more than 2 tasks"):
        monkeypatch.setattr(cvat, "_MAX", 2)
        server.state["tasks"] = [{"id": 1}, {"id": 2}, {"id": 5}]
        list(CvatSource(context(server, tmp_path))._ids("tasks"))


def test_what_is_refused(tmp_path, backup, monkeypatch):
    other = _write(tmp_path, {"a.txt": b"a"})
    assert adapters.create("cvat").detect(str(other)) is None
    assert adapters.create("cvat").detect(str(tmp_path)) is None
    assert adapters.create("cvat").detect("cvat://projects/3").needs_auth
    with pytest.raises(NotFound, match="neither"):
        CvatSource().inspect(str(other), Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(CvatSource().revisions(Scope()))
    with pytest.raises(NotFound, match="needs a connection"):
        CvatSource().inspect("cvat://", Scope())
    source = CvatSource()
    source.inspect(str(backup), Scope())
    with pytest.raises(NotFound, match="not there"):
        list(source.files("x"))
    with pytest.raises(NotFound, match="not in the backup"):
        source.open(FileItem("a", 1, key=f"{backup}\0nope"))
    with pytest.raises(Damaged, match="not a usable name"):
        CvatSource().inspect(str(_write(tmp_path, {"task.json": {}, "../x": b""})), Scope())
    with pytest.raises(Damaged, match="not valid JSON"):
        CvatSource().inspect(str(_write(tmp_path, {"task.json": b"{"})), Scope())
    monkeypatch.setattr(cvat, "_LARGE", 1)
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as made:
        made.writestr("task.json", "{}")
        made.writestr("zeros", b"\0" * 2_000_000)
    with pytest.raises(Damaged, match="far more"):
        CvatSource().inspect(str(bomb), Scope())


def test_no_projects_at_all(server, tmp_path, monkeypatch):
    monkeypatch.setattr(cvat, "_MAX", 1)
    server.state["tasks"] = []
    assert list(CvatSource(context(server, tmp_path))._ids("tasks")) == []
    monkeypatch.setattr(cvat, "range", lambda *a: iter(()), raising=False)
    assert list(CvatSource(context(server, tmp_path))._ids("tasks")) == []

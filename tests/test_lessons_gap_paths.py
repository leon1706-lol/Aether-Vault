"""lessons: registry-backed update/show failure modes."""
import types

import pytest
from click.testing import CliRunner

from python.av_cli import cmd_lessons
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.text = status, body or {}, "no"

    def json(self):
        return self._body


class Client:
    server_url = "http://reg"

    def __init__(self, online=True, uploads=True, reply=None):
        self.online, self.uploads, self.reply = online, uploads, reply or Resp(201, {"id": "abcdefghij"})
        self.session = types.SimpleNamespace(post=lambda url, json: self.reply, get=lambda url, params=None: self.reply)

    def server_available(self):
        return self.online

    def upload_object(self, path, object_id):
        return self.uploads

    def download_object(self, object_id, path):
        return False


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    (tmp_path / "l.json").write_text("{}")
    return tmp_path


def test_lessons_update_outcomes(repo, monkeypatch):
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(online=False))
    assert av("lessons", "update", "l.json").exit_code == 13
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(uploads=False))
    assert "Failed to upload" in av("lessons", "update", "l.json").output
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(reply=Resp(500)))
    assert "rejected the lessons update" in av("lessons", "update", "l.json").output
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client())
    assert "Lessons updated (abcdefgh)" in av("lessons", "update", "l.json").output


def test_lessons_show_downloads_a_missing_document(repo, monkeypatch):
    from python.av_engine import casobj

    reads = []
    monkeypatch.setattr(casobj, "read_object", lambda root, oid: reads.append(oid) or (None if len(reads) == 1 else {"a": 1}))
    client = Client(reply=Resp(200, {"id": "i", "object_id": "o" * 64}))
    client.download_object = lambda oid, dest: True
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: client)
    assert len(reads) == 0 and av("--output", "json", "lessons", "show").exit_code == 0 and len(reads) == 2


def test_lessons_search_lists_matches_and_handles_none(repo, monkeypatch):
    row = {"id": "abcdefghij", "object_id": "o" * 64, "created_at": "2026-01-01T00:00:00"}
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(reply=Resp(200, {"lessons": [row]})))
    text = av("lessons", "search", "warm")
    assert text.exit_code == 0 and "abcdefgh" in text.output
    data = av("--output", "json", "lessons", "search", "warm", "--limit", "5")
    assert data.exit_code == 0 and '"lessons"' in data.output
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(reply=Resp(500)))
    assert "No lessons version mentions that." in av("lessons", "search", "warm").output
    monkeypatch.setattr(cmd_lessons, "_client", lambda root: Client(online=False))
    assert av("lessons", "search", "warm").exit_code == 13

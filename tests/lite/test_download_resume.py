"""Interrupted downloads continue with a Range request; wrong bytes are never published."""
from __future__ import annotations

import hashlib

import pytest
import requests

from python.av_engine.client import VaultClient

DATA = bytes(range(256)) * 10_000
DIGEST = hashlib.sha256(DATA).hexdigest()


class Response:
    def __init__(self, status, body=b"", headers=None, break_after=None):
        self.status_code, self.body, self.headers, self.break_after = status, body, headers or {}, break_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, chunk_size):
        sent = self.body if self.break_after is None else self.body[:self.break_after]
        for i in range(0, len(sent), 65536):
            yield sent[i:i + 65536]
        if self.break_after is not None:
            raise requests.exceptions.ConnectionError("connection lost")


@pytest.fixture
def server(monkeypatch):
    client = VaultClient("http://localhost:1")
    calls: list[str | None] = []
    replies: list[Response] = []

    def get(url, **kwargs):
        calls.append(kwargs.get("headers", {}).get("Range"))
        return replies.pop(0)

    monkeypatch.setattr(client.session, "get", get)
    monkeypatch.setattr(client, "_raise_for_auth", lambda resp: None)
    return client, calls, replies


def test_resume_sends_only_the_rest(server, tmp_path):
    client, calls, replies = server
    dest = tmp_path / "obj"
    replies.append(Response(200, DATA, break_after=200_000))
    assert client.download_object(DIGEST, dest) is False
    have = (tmp_path / "obj.part").stat().st_size
    assert have == 200_000 and not dest.exists()
    replies.append(Response(206, DATA[have:]))
    assert client.download_object(DIGEST, dest) is True
    assert calls == [None, f"bytes={have}-"] and dest.read_bytes() == DATA and not (tmp_path / "obj.part").exists()


def test_a_server_without_range_support_starts_over(server, tmp_path):
    client, _, replies = server
    (tmp_path / "obj.part").write_bytes(b"old")
    replies.append(Response(200, DATA))
    assert client.download_object(DIGEST, tmp_path / "obj") and (tmp_path / "obj").read_bytes() == DATA


def test_wrong_kept_bytes_are_dropped_and_fetched_once_more(server, tmp_path):
    client, calls, replies = server
    (tmp_path / "obj.part").write_bytes(b"garbage")
    replies += [Response(206, DATA[7:]), Response(200, DATA)]
    assert client.download_object(DIGEST, tmp_path / "obj") and calls == ["bytes=7-", None]


def test_range_not_satisfiable_restarts(server, tmp_path):
    client, calls, replies = server
    (tmp_path / "obj.part").write_bytes(b"x" * (len(DATA) + 5))
    replies += [Response(416), Response(200, DATA)]
    assert client.download_object(DIGEST, tmp_path / "obj") and len(calls) == 2


def test_wrong_bytes_are_refused(server, tmp_path, capsys):
    client, _, replies = server
    replies.append(Response(200, b"not it"))
    assert client.download_object(DIGEST, tmp_path / "obj") is False
    assert not list(tmp_path.iterdir()) and "corrupt" in capsys.readouterr().err
    (tmp_path / "obj.part").write_bytes(b"a")
    replies += [Response(206, b"bad"), Response(206, b"bad")]
    assert client.download_object(DIGEST, tmp_path / "obj") is False and not (tmp_path / "obj").exists()
    replies.append(Response(404))
    assert client.download_object(DIGEST, tmp_path / "obj") is False


def test_two_416_replies_give_up(server, tmp_path):
    client, _, replies = server
    (tmp_path / "obj.part").write_bytes(b"x")
    replies.append(Response(416))

    class Sticky(Response):
        def __enter__(self):
            (tmp_path / "obj.part").write_bytes(b"x")
            return self

    replies.append(Sticky(416))
    assert client.download_object(DIGEST, tmp_path / "obj") is False

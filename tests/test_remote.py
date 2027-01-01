"""`av_engine.remote` and `av_cli.online`: one address, one reachability check, one status-to-error rule."""
from __future__ import annotations

import json
from types import SimpleNamespace

import click
import pytest

from av_cli import online
from av_core.errors import AVError
from av_engine import remote
from av_engine.refusals import AuthenticationError

URL = "http://registry.test"


class Reply:
    def __init__(self, status: int, body=None, text: str = ""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        return self._body


def client(reply=None, *, online_=True, seen=None, error=None):
    def send(url, **kwargs):
        if seen is not None:
            seen.append((url, kwargs))
        if error:
            raise error
        return reply

    session = SimpleNamespace(get=send, post=send, patch=send, delete=send)
    return SimpleNamespace(server_url=URL, session=session, server_available=lambda: online_)


def test_the_registry_of_a_repository_is_its_configured_one(repo):
    assert remote.registry(repo).server_url == "http://localhost:8000"
    assert online.registry(repo).server_url == "http://localhost:8000"


def test_an_unreachable_registry_is_refused_with_the_reason(monkeypatch, tmp_path):
    monkeypatch.setattr(remote, "registry", lambda root: client(online_=False))
    with pytest.raises(AVError) as caught:
        remote.require_online(tmp_path, "budgets are server-authoritative.")
    assert caught.value.exit_code == 13
    assert caught.value.message == f"Registry unreachable at {URL} — budgets are server-authoritative."
    monkeypatch.setattr(remote, "registry", lambda root: client())
    assert remote.require_online(tmp_path, "x").server_url == URL


def test_the_response_itself_with_its_own_time_limit():
    seen: list = []
    reply = remote.send(client(Reply(503), seen=seen), "POST", "/api/x", timeout=5, data=b"blob")
    assert reply.status_code == 503 and seen == [(f"{URL}/api/x", {"data": b"blob", "timeout": 5})]


def test_a_request_sends_only_what_it_has():
    seen: list = []
    assert remote.call(client(Reply(201, {"id": 1}), seen=seen), "POST", "/api/x", json={"a": 1}) == {"id": 1}
    assert remote.call(client(Reply(200, []), seen=seen), "get", "/api/x", params={"q": "z"}) == []
    assert seen == [(f"{URL}/api/x", {"json": {"a": 1}}), (f"{URL}/api/x", {"params": {"q": "z"}})]
    limited = client(Reply(200, {}), seen=seen)
    limited._timeout = 7
    remote.call(limited, "delete", "/api/x")
    assert seen[-1][1] == {"timeout": 7}


@pytest.mark.parametrize("status, code, message", [
    (409, "validation", "Update refused: HTTP 409 taken"),
    (403, "scope_denied", "Your token lacks the admin scope."),
])
def test_another_status_raises_its_code(status, code, message):
    with pytest.raises(AVError) as caught:
        remote.call(client(Reply(status, text="taken")), "get", "/api/x", failed="Update refused",
                    errors={403: ("scope_denied", "Your token lacks the admin scope.")})
    assert (caught.value.code, caught.value.message) == (code, message)


def test_a_status_without_a_message_shows_the_servers_words():
    with pytest.raises(AVError) as caught:
        remote.call(client(Reply(422, {"detail": "bad issuer"})), "post", "/api/x", errors={422: ("validation", None)})
    assert (caught.value.code, caught.value.message) == ("validation", "bad issuer")


def test_a_rejected_token_is_an_authentication_error():
    with pytest.raises(AuthenticationError):
        remote.call(client(Reply(401)), "get", "/api/x")


def test_no_answer_goes_up_unless_the_caller_names_the_refusal():
    with pytest.raises(ConnectionError):
        remote.call(client(error=ConnectionError("down")), "get", "/api/x")
    with pytest.raises(AVError) as caught:
        remote.call(client(error=ConnectionError("down")), "get", "/api/x", offline="Nothing changed.")
    assert (caught.value.code, caught.value.message) == ("unreachable_queued", "Nothing changed.")
    locked = ConnectionError("locked")
    locked.av_code = "account_locked"
    with pytest.raises(ConnectionError):
        remote.call(client(error=locked), "get", "/api/x", offline="Nothing changed.")


def test_a_lookup_may_come_back_empty():
    assert remote.look(client(Reply(200, {"a": 1})), "/api/x") == {"a": 1}
    assert remote.look(client(Reply(404)), "/api/x") is None
    with pytest.raises(AuthenticationError):
        remote.look(client(Reply(401)), "/api/x")


@pytest.mark.parametrize("use", [
    lambda root: online.require(root, "plans are server-authoritative."),
    lambda root: online.call(client(Reply(500, text="boom")), "get", "/api/x", command="plan show"),
])
def test_a_command_ends_with_the_exit_code(use, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(remote, "registry", lambda root: client(online_=False))

    @click.command("show")
    @click.option("--output", default="json")
    def show(output):
        click.get_current_context().obj = {"output": output}
        use(tmp_path)

    with pytest.raises(SystemExit) as caught:
        show.main([], standalone_mode=False)
    assert caught.value.code in (13, 15)


def test_a_command_gets_the_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(remote, "registry", lambda root: client())
    assert online.require(tmp_path, "x").server_url == URL
    assert online.call(client(Reply(200, {"ok": 1})), "get", "/api/x") == {"ok": 1}
    assert json.dumps(online.look(client(Reply(200, {})), "/api/x")) == "{}"

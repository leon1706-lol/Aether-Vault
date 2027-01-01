"""No credential goes over plain http to another machine unless that remote was opted in."""
from __future__ import annotations

import json
import socket

import pytest

from python.av_engine import transport
from python.av_engine import remotes
from python.av_cli import core
from python.av_engine.client import VaultClient
from python.av_engine.exceptions import InsecureTransportError

LAN = "http://192.0.2.7:8000"


@pytest.fixture(autouse=True)
def forget(monkeypatch):
    monkeypatch.setattr(transport, "_allowed", set())


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:1", "http://127.9.9.9", "http://[::1]:8000",
                                 "https://example.org", ""])
def test_loopback_and_https_are_fine(url):
    assert transport.refusal(url) is None


def test_other_hosts_are_refused_until_opted_in():
    assert "https://" in transport.refusal(LAN)
    transport.check(LAN, None)  # nothing secret to leak
    with pytest.raises(InsecureTransportError):
        transport.check(LAN, "token")
    transport.allow(LAN + "/")
    transport.check(LAN, "token")


@pytest.mark.parametrize("found,loopback", [(["127.0.0.1", "::1"], True), (["127.0.0.1", "192.0.2.1"], False), ([], False)])
def test_a_name_is_loopback_only_if_every_address_is(monkeypatch, found, loopback):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", (address, 0)) for address in found])
    assert transport.is_loopback("box.local") is loopback


def test_an_unresolvable_name_is_not_loopback(monkeypatch):
    def fail(*_):
        raise OSError("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert not transport.is_loopback("nowhere.invalid")


def test_the_client_never_sends_the_token():
    client = VaultClient(LAN, "secret")
    assert "Authorization" not in client.session.headers
    for call in (client.server_available, lambda: client.session.get(LAN)):
        with pytest.raises(InsecureTransportError):
            call()
    assert VaultClient(LAN).insecure is None  # anonymous http stays allowed


def test_the_opt_in_is_per_remote_and_dropped_with_a_new_url():
    cfg = remotes.add_remote({}, "origin", LAN)
    cfg = remotes.add_remote(cfg, "lab", "http://198.51.100.1")
    cfg = remotes.set_url(cfg, "origin", LAN, True)
    cfg = remotes.set_url(cfg, "lab", "http://198.51.100.1", True)
    assert transport.insecure_remotes(cfg) == {"origin": LAN, "lab": "http://198.51.100.1"}
    cfg = remotes.set_url(remotes.set_url(cfg, "origin", LAN), "lab", "http://198.51.100.2")
    assert transport.insecure_remotes(cfg) == {}


def with_token(repo):
    path = repo / ".av" / "config"
    path.write_text(json.dumps({**json.loads(path.read_text()), "remote_url": LAN, "remote_api_token": "secret"}))


def test_a_commit_is_kept_and_queued_and_push_says_why(repo, av):
    with_token(repo)
    (repo / "a").write_text("a")
    av("add", "a")
    result = av.json("commit", "-m", "m")
    assert result["data"]["queued_reason"] == "insecure_transport"
    assert len(core.load_pending_push(repo)) == 1
    assert "plain http" in av.json("push", code=15)["error"]["message"]
    assert "plain http" in av("doctor").output
    (repo / "b").write_text("b")
    av("add", "b")
    assert "Commit saved and queued" in av("commit", "-m", "n").output


def test_opting_in_is_said_out_loud(repo, av):
    with_token(repo)
    out = av("remote", "set-url", "origin", LAN, "--allow-insecure-auth").output
    assert "can read the token" in out
    transport._allowed.clear()
    core.load_config(repo)
    assert transport.refusal(LAN) is None
    assert "may receive your token" in av("doctor").output

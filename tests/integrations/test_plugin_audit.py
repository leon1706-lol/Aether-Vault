"""The registry of a company keeps the same line about a plugin as the computer does."""
from __future__ import annotations

from av_engine import client
from av_engine import editions
from av_integrations.plugins import manager
from _engine_patch import patch_engine  # noqa: E402

SEND = manager._to_registry  # the real one, taken before the tests switch it off


class Session:
    sent: list = []

    def post(self, url, json, timeout):
        self.sent.append((url, json))
        raise OSError("the registry is away")  # never stops a plugin command


class Client:
    def __init__(self, url, token=None):
        self.server_url, self.session = url, Session()


def test_main_in_a_repository_with_a_registry_reports_and_nothing_else_does(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "VaultClient", Client)
    patch_engine(monkeypatch, "find_repo_root", lambda: tmp_path)
    patch_engine(monkeypatch, "load_config", lambda root: {"remote_url": "http://registry.invalid"})
    patch_engine(monkeypatch, "resolve_remote", lambda root: ("http://registry.invalid", None))
    monkeypatch.setattr(editions, "is_lite", lambda: False)
    record = {"event": "installed", "plugin": "demo", "version": "1.0.0", "files": {"secret": "x"}}
    SEND(record)
    assert Session.sent == [("http://registry.invalid/api/store/events",
                             {"event": "installed", "plugin": "demo", "version": "1.0.0", "reason": ""})]
    monkeypatch.setattr(editions, "is_lite", lambda: True)
    SEND(record)
    monkeypatch.setattr(editions, "is_lite", lambda: False)
    patch_engine(monkeypatch, "find_repo_root", lambda: None)
    SEND(record)
    assert len(Session.sent) == 1

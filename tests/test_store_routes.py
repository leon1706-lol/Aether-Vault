"""The registry's read-only view of the Plugin Store."""
from __future__ import annotations

import asyncio

import pytest

from python.av_server import store_routes


@pytest.fixture(autouse=True)
def no_cache():
    store_routes._cache = None
    yield
    store_routes._cache = None


class _Index:
    def __init__(self, stale):
        self.stale = stale

    def entries(self):
        return [{"id": "csv", "label": "public"}]


def _ask():
    return asyncio.run(store_routes.store_index())


@pytest.mark.parametrize("stale,note", [("", ""), ("offline", "The store cannot be reached; this is an earlier copy.")])
def test_listed_and_own_plugins(monkeypatch, stale, note):
    from av_integrations.plugins import store

    monkeypatch.setattr(store, "fetch", lambda: _Index(stale))
    found = _ask()
    ids = [e["id"] for e in found["plugins"]]
    assert ids[0] == "csv" and "git" in ids and found["note"] == note


def test_a_refused_store_leaves_the_included_ones_and_is_asked_once(monkeypatch):
    from av_integrations.plugins import PluginRefused, store

    asked = []

    def refuse():
        asked.append(1)
        raise PluginRefused("bad signature", reason="signature")

    monkeypatch.setattr(store, "fetch", refuse)
    first, second = _ask(), _ask()
    assert first == second and len(asked) == 1
    assert "only the included plugins" in first["note"] and "bad signature" not in first["note"]
    assert all(e["included"] for e in first["plugins"])


def test_the_route_is_served():
    from python.av_server.server import app

    assert "get" in app.openapi()["paths"]["/api/store/index"]

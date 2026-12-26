"""`others_idle_seconds`: the desktop app stops an idle local registry only when nothing else used it."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import python.av_server.server as server  # noqa: E402


def idle(client):
    return client.get("/api/health").json()["others_idle_seconds"]


def test_only_other_users_reset_the_quiet_time(monkeypatch):
    client = TestClient(server.app)
    monkeypatch.setattr(server, "_last_other_request", server.time.monotonic() - 500)
    assert idle(client) >= 500  # the probe itself is not use
    client.get("/api/nothing-here", headers={"Origin": "http://tauri.localhost"})
    assert idle(client) >= 500
    client.get("/api/nothing-here")
    assert idle(client) < 5

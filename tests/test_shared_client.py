"""shared_client: one session per (url, token), a changed token is a new client, the cache is bounded and droppable."""
import pytest

from python.av_engine import client as client_mod
from python.av_engine.client import drop_shared_clients, shared_client


@pytest.fixture(autouse=True)
def _clean():
    drop_shared_clients()
    yield
    drop_shared_clients()


def test_same_url_and_token_share_one_client():
    first = shared_client("https://registry:8000/", "tok")
    assert shared_client("https://registry:8000", "tok") is first
    assert first.session is shared_client("https://registry:8000", "tok").session


def test_a_changed_token_or_url_is_a_different_client():
    a = shared_client("https://r:8000", "one")
    assert shared_client("https://r:8000", "two") is not a
    assert shared_client("https://other:8000", "one") is not a
    assert shared_client("https://r:8000", None).session.headers.get("Authorization") is None
    assert a.session.headers["Authorization"] == "Bearer one"


def test_the_cache_is_bounded_and_evicts_the_least_recently_used(monkeypatch):
    closed = []
    monkeypatch.setattr(client_mod.VaultClient, "close", lambda self: closed.append(self.server_url))
    clients = [shared_client(f"https://h{i}:8000", "t") for i in range(client_mod._SHARED_MAX)]
    shared_client("https://h0:8000", "t")  # touch the oldest so h1 becomes the eviction candidate
    shared_client("https://extra:8000", "t")
    assert closed == ["https://h1:8000"] and len(client_mod._SHARED_CLIENTS) == client_mod._SHARED_MAX
    assert clients[0] is shared_client("https://h0:8000", "t")


def test_drop_closes_everything_and_reports_the_count(monkeypatch):
    closed = []
    monkeypatch.setattr(client_mod.VaultClient, "close", lambda self: closed.append(1))
    shared_client("http://a:8000", "t")
    shared_client("http://b:8000", "t")
    assert drop_shared_clients() == 2 and len(closed) == 2 and drop_shared_clients() == 0


def test_dropping_survives_a_client_whose_close_raises():
    from python.av_engine import client as client_module

    class Broken:
        def close(self):
            raise RuntimeError("boom")

    client_module._SHARED_CLIENTS[("https://x", "k")] = Broken()
    assert client_module.drop_shared_clients() == 1
    assert client_module._SHARED_CLIENTS == {}

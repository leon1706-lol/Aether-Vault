"""`av_integrations.core.service`: what the adapters of web services share."""
from __future__ import annotations

import pytest
import requests

from av_integrations.core.http import Http
from av_integrations.core.service import Service
from av_plugin_sdk import Connection, Context
from av_plugin_sdk.errors import NotFound, PluginError, RateLimited


class Adapter(Service):
    def __init__(self, context):
        self.context, self.opened = context, 0

    def _new_client(self):
        self.opened += 1
        self._need(self._server_url(), "needs a server")
        return self._http_to(self._server_url(), self._bearer())


def test_the_connection_says_where_to_go_and_how_to_sign_in():
    connection = Connection("s", "kind", url="https://example.org/api", secret="key", options={"allow_private": "true"})
    adapter = Adapter(Context(connection=connection))
    client = adapter._client()
    assert client is adapter._client() and adapter.opened == 1
    assert client.base_url == "https://example.org/api/" and client.headers == {"Authorization": "Bearer key"}
    assert client.allow_private and adapter._bearer("Token") == {"Authorization": "Token key"}


def test_without_a_connection_the_adapter_says_what_it_needs_unless_a_client_is_handed_in():
    bare = Adapter(Context())
    assert (bare._secret(), bare._option("x", "y"), bare._server_url("d"), bare._bearer()) == ("", "y", "d", {})
    with pytest.raises(NotFound, match="needs a server"):
        bare._client()
    handed = object()
    assert Adapter(Context(http=handed))._client() is handed
    with pytest.raises(NotImplementedError):
        Service._new_client(bare)


class Answer:
    status_code, headers = 429, {"Retry-After": "7"}

    def close(self):
        pass


def test_the_time_limit_the_attempts_and_the_longest_wait_are_settings():
    waited, limits = [], []

    class Session:
        def request(self, method, url, **kwargs):
            limits.append(kwargs["timeout"])
            if url.endswith("lost"):
                raise requests.ConnectionError()
            return Answer()

    http = Http("https://example.org", session=Session(), sleep=waited.append, timeout=3, attempts=2, max_wait=10)
    with pytest.raises(RateLimited):
        http.request("GET", "busy")
    with pytest.raises(PluginError):
        http.request("GET", "lost")
    assert limits == [3] * 4 and waited == [7.0, 1.0]
    with pytest.raises(RateLimited):  # asked to wait longer than allowed: no second try
        Http("https://example.org", session=Session(), sleep=waited.append, max_wait=5).request("GET", "busy")
    assert waited == [7.0, 1.0]

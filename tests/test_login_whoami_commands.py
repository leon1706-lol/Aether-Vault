"""`av login`, `av logout`, `av whoami` against a scripted registry."""
import json
import types

import pytest
import requests
from click.testing import CliRunner

from python.av_engine import session_store
from av_areas.accounts.service import session
from av_core import operations
from av_engine import sso
from python.av_cli.main import cli


def R(status=200, body=None, ctype="application/json"):
    return types.SimpleNamespace(status_code=status, json=lambda: body, text=json.dumps(body),
                                 headers={"content-type": ctype})


class Http:
    def __init__(self, routes):
        self.routes = routes

    def go(self, method):
        def call(url, **k):
            for (m, suffix), reply in self.routes.items():
                if m == method and url.endswith(suffix):
                    if isinstance(reply, list):
                        reply = reply.pop(0) if len(reply) > 1 else reply[0]
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
            raise AssertionError(f"unrouted {method} {url}")
        return call


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    saved = {}
    monkeypatch.setattr(session_store, "save_session", lambda **kw: saved.update(kw))
    monkeypatch.setattr(session_store, "load_session", lambda: saved or None)
    monkeypatch.setattr(session_store, "clear_session", lambda: saved.clear())
    monkeypatch.setattr(sso.time, "sleep", lambda s: None)
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(RuntimeError()))

    def serve(routes):
        http = Http(routes)
        monkeypatch.setattr(requests, "get", http.go("GET"))
        monkeypatch.setattr(requests, "post", http.go("POST"))

    return serve, saved


def run(*args):
    return CliRunner().invoke(cli, list(args))


DEVICE = {"device_code": "dc", "user_code": "UC", "verification_uri_complete": "http://v", "interval": 0, "expires_in": 600}
ONE = R(200, {"providers": [{"id": "p1", "kind": "oidc"}, {"id": "s", "kind": "saml"}]})
WHO = R(200, {"username": "dee", "tenant_id": "t"})


def test_login_resolves_provider(env):
    serve, saved = env
    serve({("GET", "/api/sso-providers"): ConnectionError("x")})
    assert run("login").exit_code == 13
    serve({("GET", "/api/sso-providers"): R(200, {"providers": [{"id": "a", "kind": "oidc"}, {"id": "b", "kind": "oidc"}]})})
    assert "Available: a, b" in run("login").output
    serve({("GET", "/api/sso-providers"): R(200, {"providers": []})})
    assert run("login").exit_code == 15
    assert session._url(None, operations.Context()) == "http://localhost:8000"


def test_login_device_start_failures(env):
    serve, saved = env
    serve({("POST", "/device/code"): ConnectionError("x")})
    assert run("login", "--provider", "p").exit_code == 13
    serve({("POST", "/device/code"): R(404, {})})
    assert "No such SSO provider" in run("login", "--provider", "p").output
    serve({("POST", "/device/code"): R(500, {"e": 1})})
    assert "HTTP 500" in run("login", "--provider", "p").output


def test_login_success_text_and_json(env):
    serve, saved = env
    routes = {("GET", "/api/sso-providers"): ONE, ("POST", "/device/code"): R(200, DEVICE),
              ("POST", "/device/token"): [ConnectionError("blip"), R(400, {"detail": {"error": "authorization_pending"}}),
                                          R(200, {"access_token": "T"})],
              ("GET", "/whoami"): WHO}
    serve(routes)
    out = run("login")
    assert out.exit_code == 0 and "Logged in as dee" in out.output and "User code: UC" in out.output
    assert saved["token"] == "T"
    serve({**routes, ("POST", "/device/token"): R(200, {"access_token": "T2"}), ("GET", "/whoami"): R(500, {})})
    as_json = run("--output", "json", "login", "--no-browser", "--url", "https://x/")
    assert json.loads(as_json.output)["data"] == {"url": "https://x", "username": None}


def test_login_gives_up(env):
    serve, saved = env
    serve({("POST", "/device/code"): R(200, DEVICE),
           ("POST", "/device/token"): R(400, {"detail": {"error": "expired_token"}})})
    assert run("login", "--provider", "p").exit_code == 21
    serve({("POST", "/device/code"): R(200, {**DEVICE, "expires_in": -1})})
    assert run("login", "--provider", "p").exit_code == 21
    serve({("POST", "/device/code"): R(200, DEVICE),
           ("POST", "/device/token"): [R(400, {"detail": "x"}, ctype="text/plain"), R(400, {"detail": {"error": "expired_token"}})]})
    assert run("login", "--provider", "p").exit_code == 21


def test_logout(env):
    serve, saved = env
    saved["token"] = "t"
    assert "Logged out" in run("logout").output and not saved
    assert json.loads(run("--output", "json", "logout").output)["data"]["logged_out"] is True


def test_whoami(env):
    serve, saved = env
    serve({("GET", "/whoami"): R(200, {"username": "dee", "auth_method": "sso", "tenant_id": None,
                                      "role_names": ["admin"], "scopes": ["read"]})})
    text = run("whoami").output
    assert "dee" in text and "(none -- anonymous)" in text and "roles:       admin" in text
    assert json.loads(run("--output", "json", "whoami").output)["data"]["username"] == "dee"
    saved.update(url="https://s", token="tok")
    assert "https://s" in run("whoami").output
    serve({("GET", "/whoami"): ConnectionError("x")})
    assert run("whoami").exit_code == 13
    serve({("GET", "/whoami"): R(401, {"detail": "no"})})
    assert "HTTP 401" in run("whoami").output

"""Editions, the outbound address guard, read-only and project-only callers, platform staff."""
import asyncio
import json
import socket
from types import SimpleNamespace as ns

import httpx
import dataclasses
import pytest
from fastapi import HTTPException
from starlette.datastructures import QueryParams

from av_server import access, authz, edition, netguard
from av_server.identity import Principal, env_principal
from av_server.models import DEFAULT_TENANT_ID


def run(coro):
    return asyncio.run(coro)


CLOUD_ENV = {"AV_EDITION": "cloud", "AV_TENANCY_ENFORCE": "1", "AV_CAS_ISOLATION": "isolated",
             "AV_APP_DATABASE_URL": "postgresql+asyncpg://x", "AV_SECRET_KEY": "k",
             "AV_PUBLIC_URL": "https://vault.example", "AV_SMTP_HOST": "mail"}


def test_editions_and_what_cloud_needs():
    assert edition.edition({}) == "selfhosted" and not edition.is_cloud({})
    assert edition.missing_cloud_settings({}) == [] and not edition.require_auth({}) and not edition.block_private_urls({})
    assert edition.require_auth({"AV_REQUIRE_AUTH": "1"}) and edition.block_private_urls({"AV_BLOCK_PRIVATE_URLS": "1"})
    assert edition.require_auth(CLOUD_ENV) and edition.block_private_urls(CLOUD_ENV)
    edition.check_startup(CLOUD_ENV)
    assert len(edition.missing_cloud_settings({"AV_EDITION": "cloud"})) == 6
    for name in [k for k in CLOUD_ENV if k != "AV_EDITION"]:
        with pytest.raises(RuntimeError, match=name):
            edition.check_startup({**CLOUD_ENV, name: ""})
    with pytest.raises(RuntimeError, match="AV_EDITION"):
        edition.edition({"AV_EDITION": "saas"})


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "192.168.0.9", "169.254.169.254", "0.0.0.0", "100.64.0.1",
                                     "::1", "fe80::1%eth0", "fd00::2", "::ffff:127.0.0.1", "224.0.0.1", "2002:7f00:1::"])
def test_private_addresses_are_not_public(address):
    assert not netguard.is_public(address)


def test_public_addresses_pass():
    assert netguard.is_public("93.184.216.34") and netguard.is_public("2606:4700::1111")


@pytest.mark.parametrize("url", ["ftp://example.com", "http://user:pw@example.com", "http:///path",
                                 "http://example.com:99999/", "http://127.0.0.1/", "http://169.254.169.254/latest",
                                 "http://[::1]:8000/"])
def test_bad_urls_are_blocked(url):
    with pytest.raises(netguard.BlockedURL):
        netguard.check_url(url)


def test_a_name_resolving_to_any_private_address_is_blocked(monkeypatch):
    monkeypatch.setattr(netguard, "resolve", lambda host, port: ["93.184.216.34", "10.0.0.1"])
    with pytest.raises(netguard.BlockedURL, match="private"):
        netguard.check_url("https://rebind.example/")

    def fail(host, port):
        raise socket.gaierror("no such name")

    monkeypatch.setattr(netguard, "resolve", fail)
    with pytest.raises(netguard.BlockedURL, match="resolve"):
        netguard.check_url("https://missing.example/")


def test_the_real_resolver_is_used(monkeypatch):
    monkeypatch.setattr(netguard.socket, "getaddrinfo", lambda host, port, type: [(2, 1, 6, "", ("93.184.216.34", port))])
    assert netguard.check_url("http://example.com/a").address == "93.184.216.34"


def test_requests_go_to_the_checked_address_without_redirects(monkeypatch):
    monkeypatch.setattr(netguard, "resolve", lambda host, port: ["93.184.216.34"])
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/"})

    assert netguard._client().follow_redirects is False
    monkeypatch.setattr(netguard, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    response = netguard.send("POST", "https://hooks.example:8443/in?a=1", headers={"X-T": "1"}, content=b"x")
    assert response.status_code == 302 and str(response.request.url) == "https://hooks.example:8443/in?a=1"
    assert str(seen[0].url) == "https://93.184.216.34:8443/in?a=1"
    assert seen[0].headers["host"] == "hooks.example:8443" and seen[0].headers["x-t"] == "1"
    assert seen[0].extensions["sni_hostname"] == "hooks.example"

    async def both():
        async with netguard.GuardedClient() as client:
            return (await client.get("http://plain.example/x")).status_code, (await client.post("http://plain.example/x")).status_code

    assert run(both()) == (302, 302) and seen[-1].headers["host"] == "plain.example"


def test_ipv6_targets_are_bracketed(monkeypatch):
    monkeypatch.setattr(netguard, "resolve", lambda host, port: ["2606:4700::1111"])
    url, headers, _ = netguard.pinned(netguard.check_url("https://[2606:4700::1111]/p"))
    assert url == "https://[2606:4700::1111]:443/p" and headers == {"Host": "[2606:4700::1111]"}


@pytest.mark.parametrize("granted,token,strict,expected", [
    (["read"], None, False, True), (["*"], None, False, False), (["review"], None, False, False),
    (["read", "review"], None, False, False), ([], None, False, False), ([], None, True, True),
    (["*"], ["read"], False, True), (["review"], ["review"], False, False), ([], ["review"], False, False),
    (None, None, False, False),
])
def test_is_read_only(granted, token, strict, expected):
    assert authz.is_read_only(granted, token, strict) is expected


class FakeRequest:
    def __init__(self, path="/api/commits", method="POST", principal=None, path_params=None, query=None, body=None,
                 content_type="application/json", route=None):
        self.url = ns(path=path)
        self.method = method
        self.path_params = path_params or {}
        self.query_params = QueryParams(query or {})
        self.headers = {"content-type": content_type}
        self.state = ns(principal=principal, scopes=list(principal.scopes) if principal else None)
        declared = ns(query_params=[ns(alias=key) for key in self.query_params.keys()])
        self.scope = {"route": ns(path=route or path, dependant=declared)}
        self._body = body

    async def json(self):
        if self._body is None or isinstance(self._body, str):
            raise ValueError("no json")
        return self._body


def reader():
    return env_principal("r", DEFAULT_TENANT_ID, ["read"])


def member(tenant_scopes, grants):
    return Principal(username="m", tenant_id=DEFAULT_TENANT_ID, auth_method="db_token",
                     scopes=authz.effective_scopes(tenant_scopes, None) or ["read"], granted=tenant_scopes,
                     project_grants=grants, project_restricted=not tenant_scopes)


def denied(request, status=403):
    with pytest.raises(HTTPException) as info:
        run(access.enforce_access(request))
    assert info.value.status_code == status, info.value.detail


@pytest.mark.parametrize("path", ["/api/commits", "/api/objects/abc", "/api/refs/p/main", "/api/tokens"])
def test_a_reader_cannot_write(path):
    denied(FakeRequest(path=path, principal=reader(), body={"project_id": "p"}))


@pytest.mark.parametrize("path,method", [("/api/commits", "GET"), ("/api/sync/batch-objects", "POST"),
                                         ("/api/sync/batch-download", "POST"), ("/api/auth/logout", "POST"),
                                         ("/api/account/delete", "POST")])
def test_a_reader_may_still_read_and_manage_itself(path, method):
    run(access.enforce_access(FakeRequest(path=path, method=method, principal=reader())))


def test_a_route_with_its_own_scope_check_names_that_scope_itself():
    def require_scope():
        def _dependency():
            pass
        return _dependency

    request = FakeRequest(principal=reader(), path="/api/tokens")
    request.scope = {"route": ns(path="/api/tokens", dependant=ns(dependencies=[ns(call=require_scope())]))}
    request.scope["route"].dependant.dependencies[0].call.__qualname__ = "require_scope.<locals>._dependency"
    run(access.enforce_access(request))


def test_anonymous_and_writers_are_unaffected():
    run(access.enforce_access(FakeRequest()))
    run(access.enforce_access(FakeRequest(principal=env_principal("o", DEFAULT_TENANT_ID, ["*"]))))


def test_cloud_requires_a_project_and_is_strict_about_roles(monkeypatch):
    monkeypatch.setenv("AV_EDITION", "cloud")
    owner = env_principal("o", DEFAULT_TENANT_ID, ["*"])
    denied(FakeRequest(principal=owner, body={}), 422)
    denied(FakeRequest(principal=owner, path="/api/refs/main", method="PUT", path_params={"ref_name": "main"}), 422)
    run(access.enforce_access(FakeRequest(principal=owner, body={"project_id": "p"})))
    run(access.enforce_access(FakeRequest(principal=owner, path="/api/refs/p/main", method="PUT",
                                          path_params={"ref_name": "p/main"})))
    nobody = Principal(username="n", tenant_id="t", auth_method="session", scopes=["read"], granted=[])
    denied(FakeRequest(principal=nobody, body={"project_id": "p"}))


def test_project_roles_apply_to_their_project_only():
    both = member(["read"], {"p": ["review"]})
    inside = FakeRequest(principal=both, body={"project_id": "p"})
    run(access.enforce_access(inside))
    assert inside.state.scopes == ["read", "review"]
    denied(FakeRequest(principal=both, body={"project_id": "other"}))
    outside = FakeRequest(principal=both, method="GET", query={"project_id": "other"})
    run(access.enforce_access(outside))
    assert outside.state.scopes == ["read"]


def test_a_project_only_caller_stays_inside():
    only = member([], {"p": ["review"]})
    run(access.enforce_access(FakeRequest(principal=only, body={"project_id": "p"})))
    denied(FakeRequest(principal=only, body={"project_id": "q"}))
    denied(FakeRequest(principal=only, method="GET", query={"project_id": "q"}), 404)
    denied(FakeRequest(principal=only, method="GET", path="/api/runs"))
    denied(FakeRequest(principal=only, path="/api/tokens", body={}))
    run(access.enforce_access(FakeRequest(principal=only, method="GET", path="/api/projects")))
    run(access.enforce_access(FakeRequest(principal=only, path="/api/objects/abc", content_type="application/octet-stream")))
    reader_only = member([], {"p": ["read"]})
    denied(FakeRequest(principal=reader_only, body={"project_id": "p"}))
    denied(FakeRequest(principal=reader_only, path="/api/objects/abc", content_type="application/octet-stream"))


def test_the_project_is_found_in_path_query_ref_body_and_rows(monkeypatch):
    looked_up = []

    async def row(model_name, column, value, tenant_id):
        looked_up.append((model_name, column, value))
        return "from-row"

    monkeypatch.setattr(access, "_project_of_row", row)
    assert run(access.projects_of(FakeRequest(path_params={"project_id": "a"}))) == ["a"]
    assert run(access.projects_of(FakeRequest(query={"project_id": "b"}))) == ["b"]
    assert run(access.projects_of(FakeRequest(path_params={"ref_name": "c/main"}))) == ["c"]
    assert run(access.projects_of(FakeRequest(body={"project_id": "d"}))) == ["d"]
    assert run(access.projects_of(FakeRequest(body={"project_id": 7}))) == []
    assert run(access.projects_of(FakeRequest(body="not json"))) == []
    assert run(access.projects_of(FakeRequest(body=[1]))) == []
    assert run(access.named_project(FakeRequest(query={"project_id": "a"}, body={"project_id": "a"}))) == "a"
    for two in (FakeRequest(query={"project_id": "a"}, body={"project_id": "b"}),
                FakeRequest(query={"project_id": "a"}, path_params={"ref_name": "b/main"}),
                FakeRequest(query=[("project_id", "a"), ("project_id", "b")])):
        with pytest.raises(HTTPException) as refused:
            run(access.named_project(two))
        assert refused.value.status_code == 422
    assert run(access.projects_of(FakeRequest(body={"project_id": "e"}, content_type="application/octet-stream"))) == []
    assert run(access.projects_of(FakeRequest(method="GET", path_params={"run_id": "r1"}))) == ["from-row"]
    commit = FakeRequest(method="GET", path_params={"hash": "h"}, route="/api/commits/{hash}")
    assert run(access.projects_of(commit)) == ["from-row"]
    blob = FakeRequest(method="GET", path_params={"hash": "h"}, route="/api/objects/{hash}")
    assert run(access.projects_of(blob)) == []
    assert looked_up == [("DBRun", "id", "r1"), ("DBCommit", "hash", "h")]


def test_a_record_decides_its_project_and_the_workspace_has_none(monkeypatch):
    answers = {"DBRun": None, "DBWebhook": access.MISSING, "DBTrashItem": {"project_id": "gone"}}

    async def row(model_name, column, value, tenant_id, read="project_id"):
        return answers[model_name]

    monkeypatch.setattr(access, "_project_of_row", row)
    named = {"project_id": "mine"}
    assert run(access.projects_of(FakeRequest(method="GET", path_params={"run_id": "r"}, query=named))) == []  # workspace-wide
    assert run(access.projects_of(FakeRequest(method="GET", path_params={"webhook_id": "w"}, query=named))) == ["mine"]
    assert run(access.projects_of(FakeRequest(method="GET", path_params={"webhook_id": "w"}))) == []
    assert run(access.projects_of(FakeRequest(path="/api/trash/t/restore", path_params={"trash_id": "t"}, body=named))) == ["gone"]
    for nothing in (access.MISSING, {}, None):
        answers["DBTrashItem"] = nothing
        assert run(access.projects_of(FakeRequest(path="/api/trash/t/restore", path_params={"trash_id": "t"}))) == []
    assert run(access.projects_of(FakeRequest(path="/api/users", body=named))) == []
    assert run(access.projects_of(FakeRequest(path="/api/freeze/mine", path_params={"project_id": "mine"}))) == ["mine"]


def test_the_row_lookup_queries_the_model(monkeypatch):
    asked = []

    class Session:
        info: dict = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def execute(self, query):
            asked.append(str(query))
            return ns(first=lambda: ("proj",) if len(asked) == 1 else None)

    monkeypatch.setattr(access, "async_session_factory", Session)
    assert run(access._project_of_row("DBRun", "id", "r1", "t")) == "proj" and "runs.project_id" in asked[0]
    assert Session.info == {"tenant_id": "t"}
    assert run(access._project_of_row("DBRun", "id", "gone", "t")) == access.MISSING


def test_platform_routes(monkeypatch):
    def passes(role, principal, scopes):
        request = FakeRequest(principal=principal)
        request.state.scopes = scopes
        try:
            run(access.require_platform(role)(request))
            return True
        except HTTPException as exc:
            if exc.detail == {"error": "two_step_required"}:
                raise
            assert exc.status_code == 403 and "platform" in json.dumps(exc.detail)
            return False

    tenant_admin = Principal(username="a", tenant_id="other", auth_method="session", scopes=["*"])
    developer = Principal(username="d", tenant_id="other", auth_method="session", platform_role="developer")
    boss = Principal(username="b", tenant_id="other", auth_method="session", platform_role="admin", two_step=True)
    default_admin = env_principal("o", DEFAULT_TENANT_ID, ["*"])
    assert not passes("developer", tenant_admin, ["*"])
    assert passes("developer", developer, ["read"]) and not passes("admin", developer, ["*"])
    assert passes("admin", boss, []) and passes("developer", boss, [])
    assert passes("admin", default_admin, ["*"]) and passes("admin", None, None)
    assert not passes("admin", default_admin, ["review"])
    monkeypatch.setenv("AV_EDITION", "cloud")
    assert not passes("admin", default_admin, ["*"]) and passes("admin", boss, [])
    boss = dataclasses.replace(boss, two_step=False)  # staff need two-step codes in the cloud
    with pytest.raises(HTTPException) as refused:
        passes("admin", boss, [])
    assert refused.value.detail == {"error": "two_step_required"}


def test_the_address_rule_is_shared_with_the_data_sources():
    from av_server import netaddress

    assert netguard.is_public.__name__ == netaddress.is_public.__name__
    assert netaddress.is_public("93.184.216.34") and not netaddress.is_public("::ffff:10.0.0.1")

"""The accounts area through its services and `operations.run`: what the command tests do not reach."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from av_areas.accounts import area, contracts, rules
from av_areas.accounts.command import auth as auth_command
from av_areas.accounts.service import owner, protected, session
from av_areas.integrations.service import migrations
from av_cli import docker_runtime
from av_cli.main import cli
from av_core import license_check, operations
from av_core.errors import AVError
from av_engine import account_api, accounts_store, fsutil, remote, sso


@pytest.fixture(autouse=True)
def _own_accounts(tmp_path, monkeypatch):
    """Accounts, licenses and the owner's files of one test never reach the next one."""
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


class _Server:
    """The `.env` file and the restart of a server on this computer."""

    def __init__(self, **values):
        self.values, self.restarts = dict(values), 0

    def read(self, key):
        return self.values.get(key)

    def write(self, value, key):
        self.values[key] = value

    def restart(self):
        self.restarts += 1


def _run(operation, request, repo=None, **extra):
    return operations.run(operation, request, operations.Context(root=repo, extra=extra))


def _answers(monkeypatch, verb, result):
    def answer(*args, **kwargs):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(requests, verb, answer)


def _response(status=200, body=None, text="no", kind="application/json"):
    return SimpleNamespace(status_code=status, text=text, headers={"content-type": kind},
                           json=lambda: {} if body is None else body)


def test_every_operation_of_the_area_has_its_service():
    ids = [operation.id for operation in area.AREA.operations]
    assert len(ids) == len(set(ids))
    for operation in area.AREA.operations:
        assert callable(operations.resolve(operation)), operation.id


def test_secrets_stay_out_of_printed_requests():
    for request in (contracts.AddAccount("u", password="s3cret", totp="s3cret"), contracts.SetToken("s3cret"),
                    contracts.OwnerLogin("a@b", key="s3cret"), contracts.SetPin("n", "s3cret", "s3cret"),
                    contracts.AddProvider("n", "oidc", client_secret="s3cret")):
        assert "s3cret" not in repr(request)


def test_amounts_and_masked_tokens():
    assert rules.euro_cents("OFF") is None and rules.euro_cents("12.50") == 1250
    with pytest.raises(ValueError):
        rules.euro_cents("lots")
    assert "abcdefghij" not in rules.masked_token("abcdefghij")


def test_protected_mode_works_on_the_servers_own_file(repo):
    server = _Server()
    added = _run(area.ADD_TOKEN_USER, contracts.AddTokenUser("ann", expires_in_days=1, scopes=("b", "a")), repo,
                 server=server)
    assert added["added"] and added["scopes"] == ["a", "b"] and added["expires_at"] and server.restarts == 1
    assert not _run(area.ADD_TOKEN_USER, contracts.AddTokenUser("ann"), repo, server=server)["added"]
    _run(area.ADD_TOKEN_USER, contracts.AddTokenUser("bob", "plain-token-of-bob"), repo, server=server)
    users = _run(area.LIST_TOKEN_USERS, contracts.Nothing(), server=server)["users"]
    assert [user["name"] for user in users] == ["ann", "bob"] and users[1]["scopes"] is None

    rotated = _run(area.ROTATE_TOKEN, contracts.RotateToken("ann"), repo, server=server)
    assert json.loads(server.values["AV_AUTH_USERS"])["ann"] == {"token": rotated["token"],
                                                                 "expires_at": added["expires_at"]}
    assert _run(area.ROTATE_TOKEN, contracts.RotateToken("nobody"), repo, server=server)["token"] is None
    shared = _run(area.ROTATE_TOKEN, contracts.RotateToken(), repo, server=server)
    assert server.values["AV_API_TOKEN"] == shared["token"]
    assert _run(area.TOKEN_STATE, contracts.Nothing(), repo)["configured"]

    assert _run(area.REMOVE_TOKEN_USER, contracts.OneName("ann"), repo, server=server)["removed"]
    assert not _run(area.REMOVE_TOKEN_USER, contracts.OneName("ann"), repo, server=server)["removed"]
    _run(area.REMOVE_TOKEN_USER, contracts.OneName("bob"), repo, server=server)
    assert server.values["AV_AUTH_USERS"] is None
    assert _run(area.CLEAR_TOKEN, contracts.Nothing(), repo, server=server) == {"cleared": True}
    assert not _run(area.TOKEN_STATE, contracts.Nothing(), repo)["configured"]


@pytest.mark.parametrize("raw,words", [("{bad", "not valid JSON"), ("[1]", "JSON object")])
def test_a_broken_user_map_is_reported_and_left_alone(raw, words):
    server = _Server(AV_AUTH_USERS=raw)
    with pytest.raises(protected.UsersFileError, match=words):
        _run(area.LIST_TOKEN_USERS, contracts.Nothing(), server=server)
    assert server.values["AV_AUTH_USERS"] == raw


def test_the_registrys_own_sign_in(monkeypatch):
    url = "http://localhost:9"
    for verb, call in (("get", lambda: sso.oidc_providers(url)), ("post", lambda: sso.device_code(url, "p")),
                       ("get", lambda: sso.whoami(url, None))):
        _answers(monkeypatch, verb, requests.ConnectionError("down"))
        with pytest.raises(AVError) as unreachable:
            call()
        assert unreachable.value.code == "unreachable_queued"
    _answers(monkeypatch, "get", _response(500))
    assert sso.oidc_providers(url) is None and sso.identity(url, "t") == {}
    with pytest.raises(AVError, match="whoami failed"):
        sso.whoami(url, "t")
    for status, words in ((404, "No such SSO provider"), (500, "Could not start")):
        _answers(monkeypatch, "post", _response(status))
        with pytest.raises(AVError, match=words):
            sso.device_code(url, "p")
    monkeypatch.setattr(sso.time, "sleep", lambda seconds: None)
    assert sso.wait_for_token(url, {"device_code": "d", "expires_in": 0}) is None
    _answers(monkeypatch, "post", _response(400, {"detail": {"error": "expired_token"}}))
    assert sso.wait_for_token(url, {"device_code": "d"}) is None


def test_the_account_client_helpers(monkeypatch, capsys):
    account_api.show_code("CODE", "http://verify")
    assert "CODE" in capsys.readouterr().err
    _answers(monkeypatch, "post", requests.ConnectionError("down"))
    account_api.end_session("http://localhost:9", "t")  # a server that is gone ends the session itself
    with pytest.raises(AVError):
        account_api.post_open("http://localhost:9", "/x", {})
    _answers(monkeypatch, "get", requests.ConnectionError("down"))
    assert account_api.has_accounts("http://localhost:9") is False


def test_the_address_of_a_sign_in_comes_from_the_option_or_the_repository(repo):
    context = operations.Context(root=repo)
    assert session._url("http://x/", context) == "http://x"
    assert session._url(None, operations.Context()) == session.LOCAL_URL
    assert session._url(None, context).startswith("http")


# --- the accounts on this computer -------------------------------------------------------------------

URL = "http://av.test"


def test_adding_a_server_account_by_password_without_a_code(monkeypatch):
    sent = []
    monkeypatch.setattr(account_api, "call", lambda *a, **k: sent.append(k["json_body"]) or {"access_token": "t"})
    monkeypatch.setattr(account_api, "store_sign_in", lambda url, tokens, name=None: ("ann", {}))
    assert _run(area.ADD_ACCOUNT, contracts.AddAccount(URL + "/", login_name="ann", password="p")) == {
        "name": "ann", "url": URL}
    assert sent == [{"login": "ann", "password": "p"}]
    with pytest.raises(AVError, match="Give the account a name"):
        _run(area.ADD_ACCOUNT, contracts.AddAccount(URL, token="t"))


@pytest.mark.parametrize("credential", [requests.ConnectionError("offline"), None])
def test_removing_an_account_that_cannot_end_its_session(monkeypatch, credential):
    def find(url, name):
        if isinstance(credential, Exception):
            raise credential
        return credential

    accounts_store.add("ann", "server", URL, tokens={"access": "a"})
    monkeypatch.setattr(accounts_store, "credential_for", find)
    assert _run(area.REMOVE_ACCOUNT, contracts.OneName("ann")) == {"name": "ann"}
    assert "ann" not in accounts_store.load()["accounts"]


def test_the_browser_sign_in_gives_up_and_a_plain_address_is_not_signed_out_of(monkeypatch):
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"user_code": "C", "verification_uri": URL,
                                                              "device_code": "d", "expires_in": 0})
    with pytest.raises(AVError) as stopped:
        account_api.device_sign_in(URL, open_browser=False, announce=None)
    assert stopped.value.code == "login_required"
    sent = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: sent.append(a))
    account_api.end_session("http://example.org", "t")  # no token over unencrypted web access
    assert sent == []


def test_a_registry_that_lists_no_providers_is_asked_without_one(monkeypatch):
    monkeypatch.setattr(sso, "oidc_providers", lambda url: None)
    assert session._only_provider(URL) is None


# --- the owner, licenses, support ---------------------------------------------------------------------

def test_the_mailed_code_is_needed_on_a_new_computer(monkeypatch):
    monkeypatch.setattr(account_api, "post_open",
                        lambda *a: (401, {"detail": {"error": "device_code_required"}}))
    with pytest.raises(AVError) as stopped:
        _run(area.OWNER_LOGIN, contracts.OwnerLogin("a@example.org", url=URL, key="k" * 24))
    assert stopped.value.code == "login_required"


def test_only_a_signing_key_the_package_knows_is_used(monkeypatch):
    (owner.owner_dir() / "license-unknown.key").write_bytes(b"not a key")
    monkeypatch.setattr(license_check, "public_keys", lambda: {})
    with pytest.raises(AVError, match="No license signing key"):
        _run(area.ISSUE_LICENSE, contracts.IssueLicense("firm", "team", 1, 1))


def test_a_support_bundle_carries_the_named_migration(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(migrations, "diagnostics", lambda root, migration_id: {"id": migration_id})
    done = _run(area.SUPPORT_BUNDLE, contracts.SupportBundle(str(tmp_path / "out"), "m-1"), repo,
                probes=lambda root: [("status", 1.0)])
    bundle = json.loads((tmp_path / "out" / "bundle.json").read_text(encoding="utf-8"))
    assert bundle["migration"] == {"id": "m-1"} and done


def test_the_command_lines_remaining_words(repo, tmp_path, monkeypatch):
    run = CliRunner()
    record = {"slug": "acme", "entitlements": None}
    monkeypatch.setattr(remote, "administer", lambda *a, **k: record)
    assert "unrestricted" in run.invoke(cli, ["tenant", "entitlements", "show", "acme"]).output
    record["entitlements"] = {"plan": "team", "seats": 0, "features": []}
    shown = run.invoke(cli, ["tenant", "entitlements", "show", "acme"]).output
    assert "plan=team seats=unlimited features=none" in shown

    monkeypatch.setattr(account_api, "account_token", lambda *a: ("ann", {"url": URL}, "t"))
    status = {"plan": "team", "access": "", "storage_limit_bytes": None, "storage_cap_cents": None, "used_bytes": 0,
              "subscription": {"users": 1, "monthly_cents": 100, "currency": "EUR", "provider": "stripe",
                               "ends_at": None, "pending": None}}
    monkeypatch.setattr(account_api, "call", lambda *a, **k: status)
    shown = run.invoke(cli, ["billing", "status"]).output
    assert "1 user(s)" in shown and "ends" not in shown

    (tmp_path / "send").mkdir()
    (tmp_path / "send" / "note.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"id": "t-1", "due_at": None})
    sent = run.invoke(cli, ["support", "ticket", "create", "--subject", "s", "--body", "b",
                            "--attach", str(tmp_path / "send"), "--yes"])
    assert "Ticket t-1 opened." in sent.output, sent.output


def test_the_last_quiet_paths(repo, monkeypatch):
    server = _Server()
    added = _run(area.ADD_TOKEN_USER, contracts.AddTokenUser("cy", scopes=("review",)), repo, server=server)
    assert added["expires_at"] is None and "expires_at" not in server.values["AV_AUTH_USERS"]

    _run(area.KEYGEN_LICENSE, contracts.Nothing())
    key = _run(area.ISSUE_LICENSE, contracts.IssueLicense("firm", "team", 2, 30))["key"]
    assert _run(area.INSTALL_LICENSE, contracts.InstallLicense(key, local_only=True))["redeemed"] is False

    run = CliRunner()
    monkeypatch.setattr(account_api, "account_token", lambda *a: ("ann", {"url": URL}, "t"))
    monkeypatch.setattr(account_api, "call", lambda *a, **k: {"id": "t-2", "due_at": "2027-01-05T00:00:00"})
    sent = run.invoke(cli, ["support", "ticket", "create", "--subject", "s", "--body", "b"])
    assert "due by 2027-01-05" in sent.output, sent.output

    monkeypatch.setattr(requests, "get", lambda *a, **k: _response(body={"username": "dee", "auth_method": "token"}))
    assert "roles:" not in run.invoke(cli, ["whoami"]).output
    assert "waiting" not in run.invoke(cli, ["cloud", "status"]).output

    monkeypatch.setattr(docker_runtime, "check_docker_running", lambda: "stopped")
    monkeypatch.setattr(auth_command, "current_output_mode", lambda: "json")
    assert auth_command._restart_server_for_token_change(None) is False

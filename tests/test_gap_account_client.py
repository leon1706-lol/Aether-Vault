"""The client side of accounts: refusals, the browser sign-in, cloud sync and the trial commands."""
import json
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from python.av_engine import fsutil
from python.av_engine import accounts_store
from python.av_engine import sync
from python.av_cli import account_api, cmd_account
from python.av_cli.main import cli

URL = "http://cloud.test"


class Answer:
    def __init__(self, status=200, body=None, broken=False):
        self.status_code, self.body, self.broken = status, body if body is not None else {}, broken
        self.headers = {"content-type": "application/json"}

    def json(self):
        if self.broken:
            raise ValueError("not json")
        return self.body


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    repo = tmp_path / "repo"
    (repo / ".av").mkdir(parents=True)
    (repo / ".av" / "config").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(repo)
    return repo


def server(monkeypatch, answers):
    """`account_api.call` answering from a table of (method, path)."""
    seen = []

    def call(url, method, path, **kwargs):
        seen.append((method, path, kwargs.get("json_body")))
        return answers[(method, path)]

    monkeypatch.setattr(account_api, "call", call)
    return seen


def av(*args, code=0, json_mode=False):
    result = CliRunner().invoke(cli, [*(["--output", "json"] if json_mode else []), *args])
    assert result.exit_code == code, (args, result.exit_code, result.output)
    return result.output


def signed_in(name="ann", url=URL):
    accounts_store.add(name, "server", url, tokens={"access": "token", "expires_at": 4e9})


@pytest.mark.parametrize("status,detail,code,words", [
    (402, {"error": "cost_confirmation_required", "extra_cents_per_month": 2900, "currency": "EUR"}, 15, "29.00 EUR"),
    (409, {"error": "remove_members", "members": 7}, 15, "7 members"),
    (409, {"error": "too_many_users", "max_users": 5, "offer": "enterprise"}, 15, "choose enterprise"),
    (403, {"error": "plan_required", "reason": "no_plan"}, 23, "no_plan"),
    (401, "invalid_credentials", 12, "invalid credentials"),
    (403, {"error": "scope_denied"}, 20, "scope denied"),
])
def test_every_refusal_has_its_exit_code_and_words(monkeypatch, capsys, status, detail, code, words):
    monkeypatch.setattr(requests, "request", lambda *a, **k: Answer(status, {"detail": detail}))
    with pytest.raises(SystemExit) as stopped:
        account_api.call(URL, "GET", "/x")
    assert stopped.value.code == code
    assert words in "".join(capsys.readouterr())


def test_an_unreachable_or_garbled_server(monkeypatch, capsys):
    def down(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "request", down)
    with pytest.raises(SystemExit) as stopped:
        account_api.call(URL, "GET", "/x")
    assert stopped.value.code == 13
    monkeypatch.setattr(requests, "request", lambda *a, **k: Answer(200, broken=True))
    assert account_api.call(URL, "GET", "/x") == {}


def test_account_token_needs_a_signed_in_server_account(home, monkeypatch):
    accounts_store.add("local", "private")
    with pytest.raises(SystemExit):
        account_api.account_token("local")
    signed_in()
    monkeypatch.setattr(accounts_store, "credential_for", lambda url, name: accounts_store.LOCKED)
    with pytest.raises(SystemExit) as locked:
        account_api.account_token("ann")
    assert locked.value.code == 24
    monkeypatch.setattr(accounts_store, "credential_for", lambda url, name: None)
    with pytest.raises(SystemExit) as out:
        account_api.account_token("ann")
    assert out.value.code == 12


def test_the_browser_sign_in_waits_until_it_is_confirmed(monkeypatch, capsys):
    import webbrowser

    device = {"user_code": "ABCD", "verification_uri": URL + "/device", "device_code": "d", "interval": 0}
    monkeypatch.setattr(account_api, "call", lambda *a, **k: device)
    monkeypatch.setattr(account_api.time, "sleep", lambda s: None)
    monkeypatch.setattr(account_api, "current_output_mode", lambda: "text")  # an earlier test may leave json on
    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(RuntimeError("no browser")))
    answers = iter([requests.ConnectionError("blip"), Answer(400, {"detail": {"error": "authorization_pending"}}),
                    Answer(200, {"access_token": "t"})])

    def post(*a, **k):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(requests, "post", post)
    assert account_api.device_sign_in(URL, open_browser=True)["access_token"] == "t"
    assert "ABCD" in "".join(capsys.readouterr())
    monkeypatch.setattr(requests, "post", lambda *a, **k: Answer(400, {"detail": {"error": "expired_token"}}))
    with pytest.raises(SystemExit) as stopped:
        account_api.device_sign_in(URL, open_browser=False)
    assert stopped.value.code == 21


def test_adding_listing_and_using_accounts(home, monkeypatch):
    assert "No accounts yet" in av("account", "list")
    av("account", "add", "--token", "--url", URL, code=15)
    monkeypatch.setenv("AV_PASSWORD", "secret-password")
    monkeypatch.setenv("AV_TOTP", "123456")
    seen = server(monkeypatch, {("POST", "/api/account/login"): {"access_token": "t"},
                                ("GET", "/api/account/me"): {"email": "ann@example.org"}})
    av("account", "add", "--url", URL, "--login", "ann@example.org")
    assert seen[0][2]["totp"] == "123456"
    monkeypatch.setattr(account_api, "device_sign_in", lambda url, **kw: {"access_token": "t"})
    av("account", "add", "bea", "--url", URL, "--no-browser")
    accounts_store.add("local", "private")
    assert "(local)" in av("account", "list")
    av("account", "use", "bea", "--here")
    assert json.loads((home / ".av" / "config").read_text(encoding="utf-8"))["account"] == "bea"
    monkeypatch.setattr(cmd_account, "find_repo_root", lambda: None)
    av("account", "use", "bea", "--here", code=10)
    monkeypatch.delenv("AV_PASSWORD")
    av("account", "add", "--url", URL, "--login", "x", code=15)
    monkeypatch.setattr(cmd_account.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cmd_account.click, "prompt", lambda prompt, **kw: "typed")
    assert cmd_account._secret("AV_PASSWORD", "Password") == "typed"


def test_cloud_sync_is_turned_on_shown_uploaded_and_off(home, monkeypatch):
    signed_in()
    server(monkeypatch, {("GET", "/api/account/me"): {"email_verified": False}})
    av("cloud", "on", code=15)
    server(monkeypatch, {("GET", "/api/account/me"): {"email_verified": True}})
    av("cloud", "sync", code=15)
    assert "Cloud sync is on" in av("cloud", "on")
    assert json.loads(av("cloud", "on", json_mode=True))["data"]["url"] == URL
    fsutil.atomic_write_json(home / ".av" / "pending_push", [{"commit_hash": "a" * 64, "remote": "cloud"}])
    monkeypatch.setattr("python.av_cli.cmd_cloud.load_pending_push",
                        lambda root: [{"commit_hash": "a" * 64, "remote": "cloud"}])
    assert "1 commit(s) waiting" in av("cloud", "status")
    assert json.loads(av("cloud", "status", json_mode=True))["data"]["pending"] == 1
    monkeypatch.setattr(sync, "push_queued", lambda root, remote: {"reachable": True, "drained": 1, "still_queued": 0})
    assert "Uploaded 1" in av("cloud", "sync")
    assert json.loads(av("cloud", "sync", json_mode=True))["data"]["drained"] == 1
    monkeypatch.setattr(sync, "push_queued", lambda root, remote: {"reachable": False})
    av("cloud", "sync", code=13)
    signed_in("other", "http://elsewhere.test")
    av("cloud", "on", "--account", "other", code=15)
    assert "Cloud sync is off" in av("cloud", "off")
    assert json.loads(av("cloud", "off", json_mode=True))["data"]["sync"] is False


def test_the_trial_commands(home, monkeypatch):
    signed_in()
    monkeypatch.setattr("python.av_cli.cmd_trial.device_hashes", lambda: {"machine_hash": "a" * 64})
    server(monkeypatch, {("POST", "/api/account/trial"): {"ends_at": "2027-01-01T00:00:00"},
                         ("GET", "/api/account/trial"): {"used": False}})
    assert "runs until 2027-01-01" in av("trial", "start")
    assert "ends_at" in av("trial", "start", json_mode=True)
    assert "No trial used" in av("trial", "status")
    assert json.loads(av("trial", "status", json_mode=True))["data"] == {"used": False}
    server(monkeypatch, {("GET", "/api/account/trial"): {"used": True, "ends_at": "2027-01-01T00:00:00",
                                                         "days_left": 3.0, "read_only": True}})
    assert "3 day(s) left); the workspace is read-only" in av("trial", "status")

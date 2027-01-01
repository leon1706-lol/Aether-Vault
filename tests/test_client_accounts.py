"""Accounts on this computer: the encrypted store and PIN lock on their own, then the real `av` against a real
server: locked and plan-ended commits stay queued and arrive later."""
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from test_server import AV_TEST_DATABASE_URL, AV_TEST_REDIS_URL, client, db  # noqa: F401
from test_accounts import PASSWORD, sql  # noqa: F401
from python.av_engine import fsutil  # noqa: E402,F401
from python.av_engine import accounts_store
from python.av_engine import account_api  # noqa: F401
from python.av_cli.main import cli  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
URL = "https://registry.example"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    from python.av_engine import session_store

    monkeypatch.setattr(session_store, "SESSION_PATH", tmp_path / "home" / "session.json")
    return tmp_path / "home"


def signed_in(name="ann", **tokens):
    accounts_store.add(name, "server", URL, tokens={"access": "secret-token", **tokens})


def test_tokens_are_encrypted_and_only_go_to_their_own_server(home):
    signed_in()
    assert "secret-token" not in (home / "accounts.json").read_text(encoding="utf-8")
    assert accounts_store.credential_for(URL + "/") == "secret-token"
    assert accounts_store.credential_for("https://elsewhere.example") is None
    data = accounts_store.load()
    data["accounts"]["ann"]["tokens"] = base64.b64encode(b"x" * 40).decode()
    accounts_store.save(data)
    with pytest.raises(accounts_store.AccountError):
        accounts_store.credential_for(URL)


def test_lock_and_unlock_with_stay_signed_in(home):
    signed_in()
    with pytest.raises(accounts_store.AccountError):
        accounts_store.lock("ann")  # no PIN yet
    for bad in ("12", "12345", "abcd"):
        with pytest.raises(accounts_store.AccountError):
            accounts_store.set_pin("ann", bad)
    accounts_store.set_pin("ann", "1234")
    assert accounts_store.credential_for(URL) == "secret-token"
    accounts_store.lock()
    assert accounts_store.credential_for(URL) is accounts_store.LOCKED
    accounts_store.unlock(None, "1234")
    assert accounts_store.credential_for(URL) == "secret-token"


def test_always_ask_needs_the_pin_every_fifteen_minutes(home, monkeypatch):
    signed_in()
    accounts_store.set_pin("ann", "1234")
    accounts_store.set_stay_signed_in("ann", False, "1234")
    assert accounts_store.credential_for(URL) is accounts_store.LOCKED
    accounts_store.unlock("ann", "1234")
    assert accounts_store.credential_for(URL) == "secret-token"
    later = time.time() + accounts_store.UNLOCK_SECONDS + 1
    monkeypatch.setattr(accounts_store.time, "time", lambda: later)
    assert accounts_store.credential_for(URL) is accounts_store.LOCKED
    accounts_store.unlock("ann", "1234")
    accounts_store.set_pin("ann", "9999", old="1234")
    accounts_store.unlock("ann", "9999")
    accounts_store.set_stay_signed_in("ann", True, "9999")
    assert accounts_store.credential_for(URL) == "secret-token"


def test_wrong_pins_cost_a_growing_wait_and_the_tenth_signs_out(home, monkeypatch):
    signed_in()
    accounts_store.set_pin("ann", "1234")
    accounts_store.lock("ann")
    clock = [time.time()]
    monkeypatch.setattr(accounts_store.time, "time", lambda: clock[0])
    for _ in range(5):
        with pytest.raises(accounts_store.AccountError, match="wrong PIN"):
            accounts_store.unlock("ann", "0000")
    with pytest.raises(accounts_store.AccountError, match="wait 6"):
        accounts_store.unlock("ann", "1234")
    for _ in range(4):
        clock[0] += 10_000
        with pytest.raises(accounts_store.AccountError):
            accounts_store.unlock("ann", "0000")
    clock[0] += 10_000
    with pytest.raises(accounts_store.AccountError, match="ten wrong"):
        accounts_store.unlock("ann", "0000")
    assert accounts_store.load()["accounts"]["ann"]["tokens"] is None


def test_an_expired_token_is_refreshed_once(home, monkeypatch):
    calls = []

    def refresh(url, token):
        calls.append(token)
        return {"access": "new-token", "refresh": "r2", "expires_at": time.time() + 900}

    monkeypatch.setattr(accounts_store, "_refresh", refresh)
    signed_in(refresh="r1", expires_at=time.time() - 1)
    assert accounts_store.credential_for(URL) == "new-token"
    assert accounts_store.credential_for(URL) == "new-token" and calls == ["r1"]
    signed_in("bob", refresh="r3", expires_at=0)
    monkeypatch.setattr(accounts_store, "_refresh", lambda *a: None)
    assert accounts_store.credential_for(URL, "bob") is None
    assert accounts_store.load()["accounts"]["bob"]["tokens"] is None


def test_an_old_session_becomes_the_first_account(home):
    from python.av_engine import session_store

    session_store.save_session(token="sso-token", url=URL, username="kim")
    assert accounts_store.credential_for(URL) == "sso-token"
    assert [a["name"] for a in accounts_store.describe()] == ["kim"]


def test_account_commands(home, monkeypatch, tmp_path):
    run = CliRunner()
    invoke = lambda *args: run.invoke(cli, ["--output", "json", "account", *args])  # noqa: E731
    assert invoke("create", "me").exit_code == 0
    monkeypatch.setenv("AV_TOKEN", "registry-token")
    assert invoke("add", "work", "--url", URL, "--token").exit_code == 0
    assert json.loads(invoke("list").output)["data"]["accounts"][1]["active"] is True
    assert invoke("use", "me").exit_code == 0
    assert invoke("use", "nobody").exit_code == 15
    assert invoke("pin", "me").exit_code == 15  # no AV_PIN and no prompt in JSON mode
    monkeypatch.setenv("AV_PIN", "1234")
    for command in (("pin", "me"), ("lock", "me"), ("unlock", "me"), ("stay-signed-in", "off", "me")):
        assert invoke(*command).exit_code == 0, command
    assert invoke("remove", "work").exit_code == 0
    assert invoke("remove", "me").exit_code == 0
    assert json.loads(invoke("list").output)["data"]["accounts"] == []


# --- real server, real command line -----------------------------------------------------------

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def registry(db, tmp_path):  # noqa: F811
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "python"), "DATABASE_URL": AV_TEST_DATABASE_URL,
           "REDIS_URL": AV_TEST_REDIS_URL, "AV_DATA_DIR": str(tmp_path / "data"), "AV_ACCOUNTS": "1",
           "AV_REQUIRE_AUTH": "1", "AV_JOBS": "0", "AV_PLAN_CACHE_SECS": "0", "AV_PUBLIC_URL": url}
    env.pop("AV_API_TOKEN", None)
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "av_server.server:app", "--port", str(port)],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import requests

        for _ in range(150):
            try:
                if requests.get(f"{url}/api/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.2)
        else:
            pytest.fail("the test server did not start")
        yield url
    finally:
        server.terminate()
        server.wait(timeout=30)
        sql("UPDATE tenants SET settings = NULL")


def test_locked_and_ended_plan_commits_stay_queued_and_arrive_later(registry, tmp_path):
    import requests

    home, repo = tmp_path / "user", tmp_path / "repo"
    home.mkdir()
    repo.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "python"), "HOME": str(home), "USERPROFILE": str(home),
           "AV_NO_DAEMON": "1", "AV_PASSWORD": PASSWORD, "AV_PIN": "1234", "AV_NO_UPDATE_CHECK": "1"}
    env.pop("AV_API_TOKEN", None)

    def av(*args, code=0):
        done = subprocess.run([sys.executable, "-m", "av_cli.main", "--output", "json", *args], cwd=repo, env=env,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        assert done.returncode == code, (args, done.returncode, done.stdout, done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    signup = requests.post(f"{registry}/api/account/signup", json={"username": "boss", "password": PASSWORD}, timeout=30)
    assert signup.status_code == 200, signup.text
    av("init", "--mode", "local", "--yes", "--no-repl")
    av("config", "--remote-url", registry)
    av("account", "add", "--url", registry, "--login", "boss")
    av("account", "pin")

    def commit(name, code=0):
        (repo / name).write_text(name, encoding="utf-8")
        av("add", name)
        return av("commit", "-m", name, code=code)

    before = sql("SELECT count(*) FROM commits")[0][0]  # other tests share this database
    assert commit("one.txt")["ok"]
    av("account", "lock")
    assert commit("two.txt")["data"]["queued_reason"] == "account_locked"  # queued work exits 0, as always
    assert av("push", code=24)["error"]["code"] == "account_locked"
    av("account", "unlock")
    assert av("push")["data"]["drained"] == 1

    account = sql("SELECT id FROM accounts WHERE username = 'boss'")[0][0]
    sql("INSERT INTO trials (id, account_id, workspace_id, started_at, ends_at) VALUES"
        f" ('t1', '{account}', '00000000-0000-0000-0000-000000000001', now() - interval '20 days', now() - interval '6 days')")
    assert commit("three.txt")["data"]["queued_reason"] == "plan_required"
    refused = av("push", code=23)
    assert refused["error"]["code"] == "plan_required" and "trial" in refused["error"]["message"]
    sql("DELETE FROM trials")
    assert av("push")["data"]["drained"] == 1
    assert sql("SELECT count(*) FROM commits")[0][0] == before + 3


def test_a_locked_account_refuses_every_request_with_its_own_code(home, tmp_path):
    from python.av_engine.client import AccountLockedError, PlanRequiredError, VaultClient

    client_ = VaultClient(URL, accounts_store.LOCKED)
    assert client_.locked and "Authorization" not in client_.session.headers
    for call in (client_.server_available, lambda: client_.get_commit("a" * 64)):
        with pytest.raises(AccountLockedError):
            call()

    class Refused:
        status_code = 403

        @staticmethod
        def json():
            return {"detail": {"error": "plan_required", "reason": "storage_full"}}

    with pytest.raises(PlanRequiredError, match="storage of your plan is full"):
        VaultClient(URL)._raise_for_auth(Refused())


def test_billing_commands(home, monkeypatch):
    import requests

    signed_in()
    sent = []
    subscription = {"users": 2, "monthly_cents": 2100, "currency": "EUR", "provider": "stripe",
                    "ends_at": "2027-01-31T00:00:00", "pending": {"plan": "team", "users": 1}}
    status = {"plan": "team", "access": "active", "subscription": None, "stored_bytes": 5,
              "storage_limit_bytes": 250_000_000_000}
    answers = {"status": status, "checkout": {"url": "https://pay.example", "net_cents": 800, "gross_cents": 952,
                                              "currency": "EUR"},
               "plan": {"plan": "pro", "users": 1, "when": "period_end"}, "users": {"users": 3, "when": "now"},
               "portal": {"url": "https://portal.example"}, "cancel": {"ends_at": "2027-01-31T00:00:00"},
               "storage-limit": {"storage_cap_cents": 750}}

    class Answer:
        def __init__(self, body, code=200):
            self.body, self.status_code = body, code

        def json(self):
            return self.body

    def request(method, url, headers=None, json=None, timeout=None):
        route = url.rsplit("/", 1)[1]
        sent.append((route, json))
        if route == "users" and json["users"] == 11:
            return Answer({"detail": {"error": "cost_confirmation_required", "extra_cents_per_month": 2900,
                                      "currency": "EUR"}}, 409)
        return Answer(answers[route])

    monkeypatch.setattr(requests, "request", request)
    monkeypatch.setattr("webbrowser.open", lambda url: True)
    run = CliRunner()
    invoke = lambda *args: run.invoke(cli, ["billing", *args])  # noqa: E731
    assert "unrestricted" not in invoke("status").output
    assert invoke("upgrade", "pro").exit_code == 15  # who is buying?
    bought = invoke("upgrade", "pro", "--private", "--country", "DE", "--accept-withdrawal")
    assert "9.52 EUR a month including VAT" in bought.output and sent[-1][1]["withdrawal_consent"] is True
    assert invoke("upgrade", "team", "--company", "Acme", "--country", "DE", "--no-browser").exit_code == 0
    status["subscription"] = subscription
    assert "at renewal" in invoke("status").output
    assert "next renewal" in invoke("upgrade", "pro").output
    assert "effective now" in invoke("users", "3", "--max-users", "20").output
    refused = invoke("users", "11")
    assert refused.exit_code == 15 and "29.00 EUR" in refused.output
    assert invoke("portal").exit_code == 0
    assert run.invoke(cli, ["billing", "cancel"], input="n\n").exit_code != 0
    assert "2027-01-31" in invoke("cancel", "--yes").output
    assert run.invoke(cli, ["--output", "json", "billing", "cancel"]).exit_code == 15
    assert "7.50 EUR" in invoke("storage-limit", "7.50").output and sent[-1][1] == {"cents": 750}
    answers["storage-limit"] = {"storage_cap_cents": None}
    assert "off" in invoke("storage-limit", "off").output and sent[-1][1] == {"cents": None}
    for bad in ("x", "-1", "1.005", "nan"):
        assert invoke("storage-limit", "--", bad).exit_code == 15, bad
    for args in (("status",), ("portal",), ("users", "3"), ("upgrade", "pro")):
        assert json.loads(run.invoke(cli, ["--output", "json", "billing", *args]).output)["ok"] is True
    status["subscription"] = None
    invoke("upgrade", "team", "--company", "Acme", "--country", "DE", "--referral", "abc", "--no-browser")
    assert sent[-1][1]["referral"] == "abc"
    answers.update({"referral": {"code": "abc", "invited": 2, "paid": 1, "waiting": 1, "per_year": 12},
                    "programs": {"granted": True, "percent": 50}, "services": {"ticket": "t1", "net_cents": 49900}})
    assert "--referral abc" in invoke("referral").output
    assert "50% off" in invoke("program", "academic").output
    answers["programs"] = {"granted": False, "ticket": "t2"}
    assert "show t2" in invoke("program", "startup", "--note", "five of us").output
    assert "499.00 EUR plus VAT" in invoke("service", "migration").output
    answers["services"] = {"ticket": "t3", "net_cents": 0}
    assert "included in your plan" in invoke("service", "onboarding").output

"""The owner key, the staff roles and what each may do, support tickets and the permission to read content."""
import io
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from test_accounts import PASSWORD, api, bearer, deliver, inbox, sql  # noqa: F401
from test_server import AV_TEST_DATABASE_URL, client, db, server_module, tenancy_enforced  # noqa: F401
from test_trial_and_jobs import cloud, member  # noqa: F401
from python.av_engine import fsutil  # noqa: E402
from python.av_areas.accounts.service import owner_key
from python.av_cli.main import cli  # noqa: E402
from python.av_areas.accounts.server import platform_admin  # noqa: E402
from python.av_areas.accounts.server import support  # noqa: E402

from av_core import passwords  # noqa: E402

KEY = "Owner-Key-123456"
MACHINE = {"machine_hash": "a" * 64}


def make_owner(email="boss@example.org", key=KEY, machine=MACHINE):
    """What `av_server.owner_tool set` does, run in this process."""
    from python.av_server import owner_tool

    return {"email": email, "key_hash": passwords.hash_password(key), **machine}, owner_tool


SECRET = passwords.new_totp_secret()


def set_owner(app, **kwargs):
    data, tool = make_owner(**kwargs)
    return app.portal.call(tool.set_owner, data)


def two_step(email="boss@example.org"):
    """Turns two-step codes on; staff need them in the cloud."""
    from av_server import sso_crypto

    sql(f"UPDATE accounts SET totp_secret = '{sso_crypto.encrypt_value(SECRET)}', totp_enabled_at = now() "
        f"WHERE email = '{email}'")


def mail_code(box, to):
    body = [m for address, m in box.messages if address == to][-1].replace("=\r\n", "")
    return re.search(r"\b(\d{6})\b", body.replace("\r\n", "\n").split("\n\n", 1)[1]).group(1)


def owner_login(app, email="boss@example.org", key=KEY, **extra):
    app.fresh()
    return app.post("/api/account/owner-login", json={"email": email, "key": key, **MACHINE, **extra})


def test_the_owner_signs_in_at_once_on_a_known_computer(cloud, inbox):  # noqa: F811
    set_owner(cloud)
    answer = owner_login(cloud)
    assert answer.status_code == 200, answer.text
    tokens = answer.json()
    assert answer.json()["two_step_setup_required"] is True
    two_step()
    tokens = owner_login(cloud).json()
    assert cloud.get("/api/account/me", headers=bearer(tokens)).json()["platform_role"] == "admin"
    assert cloud.get("/api/platform/staff", headers=bearer(tokens)).status_code == 200
    assert answer.json()["two_step_setup_required"] is True


def test_a_new_computer_needs_the_mailed_code(cloud, inbox):  # noqa: F811
    set_owner(cloud)
    new = {"machine_hash": "f" * 64}
    cloud.fresh()
    first = cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY, **new})
    assert first.json()["detail"]["error"] == "device_code_required"
    cloud.fresh()
    nothing = cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY})
    assert nothing.json()["detail"]["error"] == "device_required"
    deliver(cloud)
    code = mail_code(inbox, "boss@example.org")
    cloud.fresh()
    wrong = cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY, "code": "000000", **new})
    assert wrong.json()["detail"]["error"] == "invalid_device_code"
    cloud.fresh()
    good = cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY, "code": code, **new})
    assert good.status_code == 200, good.text
    cloud.fresh()
    again = cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY, **new})
    assert again.status_code == 200  # trusted now


def test_five_wrong_keys_lock_for_fifteen_minutes(cloud, monkeypatch):  # noqa: F811
    set_owner(cloud)
    for _ in range(5):
        assert owner_login(cloud, key="wrong-key-123").status_code == 401
    locked = owner_login(cloud)
    assert locked.status_code == 429 and 0 < locked.json()["detail"]["retry_after"] <= 901
    assert owner_login(cloud, email="other@example.org").status_code == 401
    monkeypatch.delenv("AV_SMTP_HOST")
    sql("UPDATE owner_keys SET locked_until = NULL")
    cloud.fresh()
    assert cloud.post("/api/account/owner-login", json={"email": "boss@example.org", "key": KEY,
                                                        "machine_hash": "9" * 64}).status_code == 503


def test_reset_by_code_or_button_ends_the_old_key_and_sessions(cloud, inbox):  # noqa: F811
    set_owner(cloud)
    tokens = owner_login(cloud).json()

    def request(email="boss@example.org"):
        cloud.fresh()
        return cloud.post("/api/account/owner-reset/request", json={"email": email})

    def finish(**body):
        cloud.fresh()
        return cloud.post("/api/account/owner-reset/finish", json=body)

    stranger = request("nobody@example.org").json()
    assert set(stranger) == {"reset_id"}
    assert finish(reset_id=stranger["reset_id"], new_key="new-key-1234", code="1").status_code == 400
    reset_id = request().json()["reset_id"]
    assert finish(reset_id=reset_id, new_key="short").status_code == 422
    assert finish(reset_id=reset_id, new_key="new-key-1234").json()["detail"]["error"] == "approval_required"
    assert finish(reset_id=reset_id, new_key="new-key-1234", code="000000").status_code == 401
    deliver(cloud)
    assert finish(reset_id=reset_id, new_key="new-key-1234", code=mail_code(inbox, "boss@example.org")).status_code == 200
    assert cloud.get("/api/account/me", headers=bearer(tokens)).status_code == 401
    assert owner_login(cloud).status_code == 401
    assert owner_login(cloud, key="new-key-1234").status_code == 200
    # the button in the mail
    reset_id = request().json()["reset_id"]
    deliver(cloud)
    body = [m for a, m in inbox.messages if a == "boss@example.org"][-1].replace("=\r\n", "").replace("=3D", "=")
    token = re.search(r"purpose=owner_reset&token=([A-Za-z0-9_\-%]+)", body).group(1)
    assert "Only confirm" in cloud.get(f"/api/account/confirm?purpose=owner_reset&token={token}").text
    cloud.fresh()
    assert "Done" in cloud.post("/api/account/confirm", data={"purpose": "owner_reset", "token": token}).text
    assert finish(reset_id=reset_id, new_key="third-key-1234").status_code == 200
    assert finish(reset_id=reset_id, new_key="fourth-key-1234").status_code == 400  # used


# --- who may do what ------------------------------------------------------------------------------

def staff_tokens(cloud, inbox):  # noqa: F811
    """(admin, developer, customer) sign-ins; the customer has a paid-like plan."""
    set_owner(cloud)
    two_step()
    admin = owner_login(cloud).json()
    dev = member(cloud, "dev@example.org")
    customer = member(cloud, "customer@example.org")
    cloud.fresh()
    granted = cloud.post("/api/platform/staff", json={"email": "dev@example.org", "role": "developer"}, headers=bearer(admin))
    assert granted.status_code == 200, granted.text
    cloud.fresh()
    unprotected = cloud.post("/api/account/login", json={"login": "dev@example.org", "password": PASSWORD}).json()
    refused = cloud.get("/api/platform/health", headers=bearer(unprotected))
    assert refused.json()["detail"]["error"] == "two_step_required"
    two_step("dev@example.org")
    cloud.fresh()
    dev = cloud.post("/api/account/login", json={"login": "dev@example.org", "password": PASSWORD,
                                                 "totp": passwords.totp_code(SECRET)}).json()
    return admin, dev, customer


def account_id(email):
    return sql(f"SELECT id FROM accounts WHERE email = '{email}'")[0][0]


def test_developers_read_masked_data_and_only_admins_change_it(cloud, inbox):  # noqa: F811
    admin, dev, customer = staff_tokens(cloud, inbox)
    ident, space = account_id("customer@example.org"), customer["workspace"]
    reads = ["/api/platform/accounts", f"/api/platform/accounts/{ident}", "/api/platform/workspaces",
             "/api/platform/tickets", "/api/platform/audit", "/api/platform/health"]
    for path in reads:
        for tokens in (admin, dev):
            assert cloud.get(path, headers=bearer(tokens)).status_code == 200, path
        assert cloud.get(path, headers=bearer(customer)).status_code == 403, path
    listed = cloud.get("/api/platform/accounts?q=customer", headers=bearer(dev)).json()
    assert listed["total"] == 0  # a developer cannot search by address
    masked = cloud.get(f"/api/platform/accounts/{ident}", headers=bearer(dev)).text
    assert "customer@example.org" not in masked and "c***@e***.org" in masked
    assert "customer@example.org" in cloud.get("/api/platform/accounts?q=customer", headers=bearer(admin)).text
    for path in reads:
        assert "@example.org" not in cloud.get(path, headers=bearer(dev)).text, path

    admin_only = [("get", "/api/platform/revenue", None), ("get", "/api/platform/staff", None),
                  ("get", "/api/platform/trials", None), ("get", "/api/platform/licenses", None),
                  ("get", "/api/platform/discounts", None), ("get", f"/api/platform/workspaces/{space}/content", None),
                  ("post", "/api/platform/staff", {"email": "dev@example.org", "role": "admin"}),
                  ("post", "/api/platform/staff/revoke", {"email": "dev@example.org"}),
                  ("post", f"/api/platform/accounts/{ident}/suspend", {}),
                  ("delete", f"/api/platform/accounts/{ident}", None),
                  ("put", f"/api/platform/workspaces/{space}/plan", {"plan": "team", "days": 30}),
                  ("post", "/api/platform/trials/none/reset", {}),
                  ("post", "/api/platform/discounts", {"workspace": space, "program": "academic"}),
                  ("delete", "/api/platform/discounts/none", None),
                  ("post", "/api/licenses/revoke", {"license_id": "lic-1"})]
    for method, path, body in admin_only:
        for tokens in (dev, customer):
            kwargs = {"headers": bearer(tokens), **({"json": body} if body is not None else {})}
            assert getattr(cloud, method)(path, **kwargs).status_code == 403, (method, path)


def test_admin_actions_are_logged_where_the_customer_sees_them(cloud, inbox):  # noqa: F811
    admin, _, customer = staff_tokens(cloud, inbox)
    ident, space = account_id("customer@example.org"), customer["workspace"]
    call = lambda method, path, **kw: getattr(cloud, method)(path, headers=bearer(admin), **kw)  # noqa: E731

    assert call("put", f"/api/platform/workspaces/{space}/plan", json={"plan": "gold", "days": 1}).status_code == 422
    assert call("put", f"/api/platform/workspaces/{space}/plan", json={"plan": "team", "days": 0}).status_code == 422
    assert call("put", "/api/platform/workspaces/none/plan", json={"plan": "team", "days": 1}).status_code == 404
    assert call("put", f"/api/platform/workspaces/{space}/plan", json={"plan": "team", "days": 30}).status_code == 200
    assert call("get", "/api/platform/licenses").json()[0]["plan"] == "team"
    added = call("post", "/api/platform/discounts", json={"workspace": space, "program": "startup"}).json()
    assert added["percent"] == 50 and call("get", "/api/platform/discounts").json()[0]["program"] == "startup"
    assert call("post", "/api/platform/discounts", json={"workspace": space, "program": "own"}).status_code == 422
    assert call("delete", f"/api/platform/discounts/{added['id']}").status_code == 200
    assert call("delete", "/api/platform/discounts/none").status_code == 404
    sql("INSERT INTO trials (id, account_id, workspace_id, started_at, ends_at) VALUES "
        f"('t1', '{ident}', '{space}', now(), now() + interval '1 day')")
    assert call("get", "/api/platform/trials").json()[0]["id"] == "t1"
    assert call("post", "/api/platform/trials/t1/reset").status_code == 200
    assert call("post", "/api/platform/trials/none/reset").status_code == 404
    sql("INSERT INTO subscriptions (id, tenant_id, provider, plan, status, users, price, discount_percent, created_at)"
        f" VALUES ('s1', '{space}', 'stripe', 'team', 'past_due', 2, "
        "'{\"base\": 0, \"per_user\": 1500, \"included_users\": 0, \"currency\": \"EUR\"}', 0, now())")
    money = call("get", "/api/platform/revenue").json()
    assert money["monthly_cents"] == {"EUR": 3000} and money["past_due"] == 1 and money["by_plan"] == {"team": 1}
    assert call("post", f"/api/platform/accounts/{ident}/suspend", json={}).json()["suspended"] is True
    assert cloud.get("/api/account/me", headers=bearer(customer)).status_code == 401
    assert call("post", f"/api/platform/accounts/{ident}/suspend", json={"suspended": False}).status_code == 200
    assert call("delete", f"/api/platform/accounts/{ident}").status_code == 200
    assert sql(f"SELECT email FROM accounts WHERE id = '{ident}'")[0][0] is None
    for path in (f"/api/platform/accounts/{account_id('boss@example.org')}", "/api/platform/accounts/none"):
        assert call("delete", path).status_code in (404, 409)
    assert call("get", "/api/platform/accounts/none").status_code == 404
    logged = {row[0] for row in sql(f"SELECT action FROM audit_log WHERE tenant_id = '{space}' AND username LIKE 'staff:%'")}
    assert {"platform.plan_granted", "platform.discount_added", "platform.trial_reset", "platform.account_suspended",
            "platform.account_deleted"} <= logged
    assert call("get", "/api/platform/audit?action=platform.trial_reset").json()[0]["workspace"] == space
    everything = json.dumps([list(map(str, row)) for row in sql("SELECT username, action, details::text FROM audit_log")])
    assert KEY not in everything and "customer@example.org" not in everything


def test_roles_need_a_proven_address_and_one_admin_stays(cloud, inbox):  # noqa: F811
    admin, _, _ = staff_tokens(cloud, inbox)
    member(cloud, "new@example.org", verified=False)
    call = lambda path, body: cloud.post(path, json=body, headers=bearer(admin))  # noqa: E731
    assert call("/api/platform/staff", {"email": "new@example.org", "role": "developer"}).json()["detail"]["error"] == "email_not_verified"
    assert call("/api/platform/staff", {"email": "new@example.org", "role": "king"}).status_code == 422
    assert call("/api/platform/staff", {"email": "no@example.org", "role": "admin"}).status_code == 404
    assert call("/api/platform/staff", {"email": "boss@example.org", "role": "developer"}).json()["detail"]["error"] == "last_admin"
    assert call("/api/platform/staff/revoke", {"email": "boss@example.org"}).json()["detail"]["error"] == "last_admin"
    assert call("/api/platform/staff/revoke", {"email": "new@example.org"}).status_code == 404
    assert call("/api/platform/staff/revoke", {"email": "dev@example.org"}).status_code == 200
    assert [row["email"] for row in cloud.get("/api/platform/staff", headers=bearer(admin)).json()] == ["boss@example.org"]
    assert platform_admin.mask_email(None) is None and platform_admin.mask_email("kim") == "k***"


# --- support --------------------------------------------------------------------------------------

def test_tickets_are_for_paid_plans_and_answered_in_the_app(cloud, inbox):  # noqa: F811
    admin, dev, customer = staff_tokens(cloud, inbox)
    send = lambda tokens, path, body=None: cloud.post(path, json=body or {}, headers=bearer(tokens))  # noqa: E731
    ask = {"subject": "push fails", "body": "exit 13", "attachment": {"health.json": "{}"}}
    assert send(customer, "/api/support/tickets", ask).json()["detail"]["error"] == "support_is_for_paid_plans"
    cloud.put(f"/api/platform/workspaces/{customer['workspace']}/plan", json={"plan": "enterprise", "days": 30},
              headers=bearer(admin))
    for bad in ({"body": "x"}, {"subject": "x"}, {**ask, "attachment": "text"}, {**ask, "attachment": {"a": "x" * 300_000}}):
        assert send(customer, "/api/support/tickets", bad).status_code == 422
    ticket = send(customer, "/api/support/tickets", ask).json()
    assert ticket["plan"] == "enterprise" and ticket["due_at"]
    ident = ticket["id"]
    assert [t["id"] for t in cloud.get("/api/support/tickets", headers=bearer(customer)).json()] == [ident]
    assert cloud.get("/api/support/tickets", headers=bearer(dev)).json() == []  # its own workspace only
    assert cloud.get(f"/api/support/tickets/{ident}", headers=bearer(dev)).status_code == 404
    queue = cloud.get("/api/platform/tickets?status=open", headers=bearer(dev)).json()
    assert queue[0]["id"] == ident
    assert cloud.get(f"/api/platform/tickets/{ident}", headers=bearer(dev)).json()["messages"][0]["body"] == "exit 13"
    assert cloud.get("/api/platform/tickets/none", headers=bearer(dev)).status_code == 404
    assert send(dev, f"/api/platform/tickets/{ident}/reply", {"body": "update av"}).json()["status"] == "answered"
    deliver(cloud)
    assert any(a == "customer@example.org" and "push fails" in m for a, m in inbox.messages)
    shown = cloud.get(f"/api/support/tickets/{ident}", headers=bearer(customer)).json()
    assert shown["messages"][-1]["author"] == "support"
    assert send(customer, f"/api/support/tickets/{ident}/reply", {"body": "thanks"}).json()["status"] == "open"
    assert send(customer, f"/api/support/tickets/{ident}/close").json()["status"] == "closed"
    assert send(dev, f"/api/platform/tickets/{ident}/reply", {"body": "bye", "close": True}).json()["status"] == "closed"


def test_content_is_readable_only_while_the_customer_allows_it(cloud, inbox):  # noqa: F811
    admin, _, customer = staff_tokens(cloud, inbox)
    space = customer["workspace"]
    content = lambda: cloud.get(f"/api/platform/workspaces/{space}/content", headers=bearer(admin))  # noqa: E731
    assert content().json()["detail"]["error"] == "no_support_grant"
    grant = lambda body: cloud.post("/api/support/grant", json=body, headers=bearer(customer))  # noqa: E731
    assert grant({"hours": 5}).status_code == 422
    assert grant({"hours": 24}).status_code == 200
    assert cloud.get("/api/support/grant", headers=bearer(customer)).json()["expires_at"]
    assert content().json()["projects"] == []
    assert cloud.delete("/api/support/grant", headers=bearer(customer)).status_code == 200
    assert content().status_code == 403
    assert cloud.get("/api/platform/workspaces/none/content", headers=bearer(admin)).status_code == 404
    logged = [row[0] for row in sql(f"SELECT action FROM audit_log WHERE tenant_id = '{space}' ORDER BY ts")]
    assert logged.count("support.content_read") == 1 and "support.access_granted" in logged


def test_business_days_skip_weekends():
    friday = datetime(2026, 12, 18, 9, 0)
    assert support.business_due(friday, 1) == datetime(2026, 12, 21, 9, 0)
    assert support.business_due(friday, 3) == datetime(2026, 12, 23, 9, 0)


def test_the_owner_tool_reads_standard_input(monkeypatch, capsys):
    from python.av_server import owner_tool

    assert owner_tool.main(["nope"]) == 2
    for text in ("not json", "{}"):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        assert owner_tool.main(["set"]) == 1
    capsys.readouterr()


# --- the command line -----------------------------------------------------------------------------

@pytest.fixture
def wired(cloud, tmp_path, monkeypatch):  # noqa: F811
    """`av` talking to the test server through requests."""
    import requests

    def request(method, url, headers=None, json=None, timeout=None):
        cloud.fresh()
        return cloud.request(method, url.removeprefix("https://testserver"), headers=headers, json=json)

    monkeypatch.setattr(requests, "request", request)
    monkeypatch.setattr(requests, "post", lambda url, **kw: request("POST", url, **kw))
    monkeypatch.setattr(requests, "get", lambda url, **kw: request("GET", url, **kw))
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setenv("DATABASE_URL", AV_TEST_DATABASE_URL)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "python"))
    return tmp_path


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, (args, result.exit_code, result.output)
    return json.loads(result.output.strip().splitlines()[-1])


def test_owner_init_login_reset_and_support_from_the_command_line(wired, inbox, monkeypatch):  # noqa: F811
    key_file = wired / "Desktop" / "key.txt"
    made = av("owner", "init", "--email", "Boss@Example.org", "--direct", "--key-file", str(key_file))
    key = owner_key.read(key_file)
    assert len(key) == 24 and key not in json.dumps(made)
    url = ["--url", "https://testserver", "--key-file", str(key_file)]
    two_step()
    av("owner", "login", "--email", "boss@example.org", *url)
    assert av("owner", "list")["data"]["staff"][0]["email"] == "boss@example.org"
    assert "no two-step codes" not in CliRunner().invoke(cli, ["owner", "list"]).output
    assert av("owner", "grant", "nobody@example.org", "--role", "developer", code=15)
    av("owner", "revoke", "boss@example.org", code=15)

    av("support", "status")
    av("support", "grant", "24")
    assert "Allowed until" in CliRunner().invoke(cli, ["support", "status"]).output
    av("support", "revoke")
    bundle = wired / "bundle"
    bundle.mkdir()
    (bundle / "health.json").write_text("{}", encoding="utf-8")
    av("support", "ticket", "create", "--subject", "s", "--body", "b", "--attach", str(bundle), code=15)
    ticket = av("support", "ticket", "create", "--subject", "s", "--body", "b", "--attach", str(bundle), "--yes")["data"]
    assert CliRunner().invoke(cli, ["support", "ticket", "create", "--subject", "s", "--body", "b", "--attach",
                                    str(bundle)], input="n\n").exit_code != 0
    assert av("support", "ticket", "list")["data"]["tickets"][0]["id"] == ticket["id"]
    assert "b" in CliRunner().invoke(cli, ["support", "ticket", "show", ticket["id"]]).output
    av("support", "ticket", "reply", ticket["id"], "--body", "more")
    av("support", "ticket", "close", ticket["id"])
    empty = wired / "empty"
    empty.mkdir()
    av("support", "ticket", "create", "--subject", "s", "--body", "b", "--attach", str(empty), "--yes", code=15)

    # a reset by mail, then on the server itself with an own key
    monkeypatch.setenv("AV_OWNER_CODE", "000000")
    av("owner", "reset-key", "--email", "boss@example.org", *url, code=12)
    monkeypatch.setenv("AV_OWNER_NEW_KEY", "short")
    av("owner", "reset-key", "--email", "boss@example.org", "--own-key", "--local", "--direct", code=15)
    monkeypatch.setenv("AV_OWNER_NEW_KEY", "12345678")
    av("owner", "reset-key", "--email", "boss@example.org", "--own-key", "--local", "--direct", "--key-file",
       str(key_file))
    assert owner_key.read(key_file) == "12345678"
    av("owner", "list", code=12)  # the old sign-in ended
    av("owner", "login", "--email", "boss@example.org", *url)
    monkeypatch.setenv("AV_OWNER_KEY", "not-the-key-at-all")
    av("owner", "login", "--email", "boss@example.org", *url, code=12)


def test_a_new_computer_on_the_command_line(wired, cloud, inbox, monkeypatch):  # noqa: F811
    from av_areas.accounts.service import owner as owner_service

    av("owner", "init", "--email", "boss@example.org", "--direct", "--key-file", str(wired / "k.txt"))
    monkeypatch.setattr(owner_service, "device_hashes", lambda: {"machine_hash": "e" * 64, "mac_hash": None})
    login = ["owner", "login", "--email", "boss@example.org", "--url", "https://testserver", "--key-file",
             str(wired / "k.txt")]
    assert av(*login, code=21)["error"]["code"] == "login_required"
    deliver(cloud)
    monkeypatch.setenv("AV_OWNER_CODE", mail_code(inbox, "boss@example.org"))
    av(*login)


def test_key_file_helpers_and_a_missing_docker(wired, monkeypatch):
    assert owner_key.read(wired / "nothing.txt") is None
    assert owner_key.is_weak("11111111111111") and not owner_key.is_weak(owner_key.random_key())
    assert owner_key.default_path().name == owner_key.FILE_NAME
    monkeypatch.setenv("PATH", str(wired))
    with pytest.raises(owner_key.OwnerKeyError, match="could not run"):
        owner_key.install_on_server("a@b.co", "k" * 24, "no-such-container", {})

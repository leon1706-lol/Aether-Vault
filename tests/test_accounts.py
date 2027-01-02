"""Accounts end to end against a real server: sign-up, mail links, sessions, two-step codes, invites, the device
sign-in, OAuth and deletion, with mail going to a local test inbox."""
import asyncio
import re
import socket
import threading
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from test_server import _truncate_all, client, db, server_module  # noqa: F401
from python.av_core import passwords  # noqa: E402
from python.av_areas.accounts.server import accounts  # noqa: E402
from python.av_server import mailer, oauth_login  # noqa: E402

PASSWORD = "correct horse battery"


class Inbox:
    """A few lines of SMTP, enough for smtplib to hand over a message."""

    def __init__(self):
        self.messages = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn, conn.makefile("rwb") as stream:
                def say(line):
                    stream.write(line + b"\r\n")
                    stream.flush()

                say(b"220 test")
                to = None
                while line := stream.readline():
                    verb = line.strip().upper()
                    if verb.startswith(b"RCPT"):
                        to = line.decode().split("<")[1].split(">")[0]
                    if verb == b"DATA":
                        say(b"354 go")
                        data = []
                        while (row := stream.readline()) not in (b".\r\n", b""):
                            data.append(row)
                        self.messages.append((to, b"".join(data).decode("utf-8", "replace")))
                    if verb == b"QUIT":
                        say(b"221 bye")
                        break
                    say(b"250 ok")


@pytest.fixture
def inbox(monkeypatch):
    box = Inbox()
    monkeypatch.setenv("AV_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("AV_SMTP_PORT", str(box.port))
    monkeypatch.setenv("AV_SMTP_SECURITY", "none")
    yield box
    box.server.close()


@pytest.fixture
def api(db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AV_ACCOUNTS", "1")
    monkeypatch.setenv("AV_SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("AV_PUBLIC_URL", "http://testserver")
    monkeypatch.delenv("AV_SMTP_HOST", raising=False)
    server_module._RATE_LIMITER.reset()
    accounts._login_limiter.reset()

    def fresh():
        server_module._RATE_LIMITER.reset()
        accounts._login_limiter.reset()

    db.fresh = fresh
    yield db
    asyncio.run(_drop_settings())


async def _drop_settings():
    import asyncpg

    from test_server import AV_TEST_DATABASE_URL

    conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        await conn.execute("UPDATE tenants SET settings = NULL WHERE id = '00000000-0000-0000-0000-000000000001'")
    finally:
        await conn.close()


def sql(statement):
    import asyncpg

    from test_server import AV_TEST_DATABASE_URL

    async def run():
        conn = await asyncpg.connect(AV_TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.fetch(statement)
        finally:
            await conn.close()

    return asyncio.run(run())


def deliver(api):
    return api.portal.call(mailer.deliver_pending)


def link_token(inbox, to):
    body = [m for address, m in inbox.messages if address == to][-1]
    plain = body.replace("=\r\n", "").replace("=3D", "=")
    return parse_qs(urlsplit(re.search(r"http://testserver\S+", plain).group(0)).query)["token"][0]


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def owner(api, email="owner@example.org"):
    api.fresh()
    body = {"password": PASSWORD, **({"email": email} if email else {"username": "boss"})}
    assert api.post("/api/account/signup", json=body).status_code == 200, "signup"
    answer = api.post("/api/account/login", json={"login": email or "boss", "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_routes_are_off_on_a_self_hosted_server_unless_switched_on(api, monkeypatch):
    monkeypatch.delenv("AV_ACCOUNTS")
    assert api.get("/api/account/options").json()["enabled"] is False
    for method, path in (("post", "/api/account/signup"), ("post", "/api/account/login"), ("get", "/api/account/confirm"),
                         ("post", "/api/account/device/code"), ("post", "/api/account/device/token"),
                         ("get", "/api/account/oauth/github/start")):
        assert getattr(api, method)(path).status_code == 404, path


def test_a_cooperation_has_an_owner_two_members_and_no_fourth(api):
    boss = owner(api, email=None)
    me = api.get("/api/account/me", headers=bearer(boss)).json()
    assert me["workspaces"][0]["plan"] == "cooperation" and me["email"] is None
    assert api.get("/api/billing/status", headers=bearer(boss)).json()["plan"] == "cooperation"
    assert api.post("/api/account/signup", json={"username": "stranger", "password": PASSWORD}).status_code == 403
    invite = api.post("/api/account/invites", json={"max_uses": 5}, headers=bearer(boss)).json()
    for name in ("ann", "ben"):
        assert api.post("/api/account/signup", json={"username": name, "password": PASSWORD,
                                                     "code": invite["code"]}).status_code == 200
    api.fresh()
    full = api.post("/api/account/signup", json={"username": "cleo", "password": PASSWORD, "code": invite["code"]})
    assert full.status_code == 403 and "seats" in full.text
    assert not sql("SELECT 1 FROM accounts WHERE username = 'cleo'")
    assert api.post("/api/account/signup", json={"username": "ann", "password": PASSWORD,
                                                 "code": invite["code"]}).status_code == 409
    assert api.post("/api/account/invites", json={}, headers=bearer(boss)).status_code == 403

    ann = api.post("/api/account/login", json={"login": "ann", "password": PASSWORD}).json()
    assert api.post("/api/account/invites", json={}, headers=bearer(ann)).status_code == 403
    assert api.get("/api/account/invites", headers=bearer(boss)).json()[0]["uses"] == 2
    assert api.delete(f"/api/account/invites/{invite['id']}", headers=bearer(boss)).status_code == 200
    assert api.delete("/api/account/invites/none", headers=bearer(boss)).status_code == 404


def test_verification_reset_and_email_change_links_work_once(api, inbox):
    tokens = owner(api)
    assert deliver(api) == 1
    assert api.get("/api/account/me", headers=bearer(tokens)).json()["email_verified"] is False
    verify = link_token(inbox, "owner@example.org")
    assert "Confirm your address" in api.get("/api/account/confirm", params={"purpose": "verify", "token": verify}).text
    assert api.get("/api/account/confirm", params={"purpose": "nope", "token": "x"}).status_code == 400
    # a verify code is not a reset code
    assert api.post("/api/account/password/reset", json={"token": verify, "password": PASSWORD}).status_code == 400
    assert api.post("/api/account/confirm", data={"purpose": "verify", "token": verify}).status_code == 200
    assert api.post("/api/account/verify-email", json={"token": verify}).status_code == 400
    assert api.post("/api/account/confirm", data={"purpose": "verify", "token": verify}).status_code == 400
    assert api.get("/api/account/me", headers=bearer(tokens)).json()["email_verified"] is True

    api.fresh()
    same = api.post("/api/account/password/forgot", json={"email": "owner@example.org"}).json()
    assert same == api.post("/api/account/password/forgot", json={"email": "nobody@example.org"}).json()
    assert deliver(api) == 1
    reset = link_token(inbox, "owner@example.org")
    sql("UPDATE email_tokens SET expires_at = now() - interval '1 day' WHERE purpose = 'password_reset'")
    assert api.post("/api/account/password/reset", json={"token": reset, "password": PASSWORD}).status_code == 400
    api.post("/api/account/password/forgot", json={"email": "owner@example.org"})
    deliver(api)
    reset = link_token(inbox, "owner@example.org")
    weak = api.post("/api/account/confirm", data={"purpose": "reset", "token": reset, "password": "short"})
    assert weak.status_code == 422
    assert api.post("/api/account/confirm", data={"purpose": "reset", "token": reset,
                                                  "password": "a new long password"}).status_code == 200
    assert api.get("/api/account/me", headers=bearer(tokens)).status_code == 401  # other sessions ended
    api.fresh()
    tokens = api.post("/api/account/login", json={"login": "owner@example.org", "password": "a new long password"}).json()

    assert api.post("/api/account/email/change", json={"email": "new@example.org", "password": "wrong password!"},
                    headers=bearer(tokens)).status_code == 401
    assert api.post("/api/account/email/change", json={"email": "new@example.org", "password": "a new long password"},
                    headers=bearer(tokens)).status_code == 200
    assert deliver(api) == 2
    notice = [m for a, m in inbox.messages if a == "owner@example.org"][-1]
    assert "new@example.org" in notice.replace("=\r\n", "")
    change = link_token(inbox, "new@example.org")
    assert api.post("/api/account/confirm", data={"purpose": "change", "token": change}).status_code == 200
    assert api.get("/api/account/me", headers=bearer(tokens)).json()["email"] == "new@example.org"
    assert sql("SELECT email FROM users WHERE account_id IS NOT NULL")[0]["email"] == "new@example.org"


def test_signup_does_not_reveal_whether_an_address_exists(api, inbox):
    owner(api)
    api.fresh()
    deliver(api)
    again = api.post("/api/account/signup", json={"email": "owner@example.org", "password": PASSWORD})
    assert again.status_code == 403  # a stranger needs an invitation on a self-hosted server
    login = api.post("/api/account/login", json={"login": "nobody@example.org", "password": PASSWORD})
    wrong = api.post("/api/account/login", json={"login": "owner@example.org", "password": "not the password"})
    assert login.status_code == wrong.status_code == 401 and login.json() == wrong.json()


def test_guessing_one_login_is_limited_and_passwords_have_a_minimum(api):
    owner(api)
    api.fresh()
    codes = [api.post("/api/account/login", json={"login": "owner@example.org", "password": "wrong password"}).status_code
             for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    api.fresh()
    assert api.post("/api/account/signup", json={"username": "x", "password": "short"}).status_code == 422
    assert api.post("/api/account/signup", json={"password": PASSWORD}).status_code == 422
    assert api.post("/api/account/signup", json={"email": "bad", "password": PASSWORD}).status_code == 422
    assert api.post("/api/account/password/forgot", json={"email": "a@example.org"}).status_code == 503


def test_refresh_rotates_and_a_reused_token_ends_the_sign_in(api):
    first = owner(api)
    other = api.post("/api/account/login", json={"login": "owner@example.org", "password": PASSWORD}).json()
    second = api.post("/api/account/refresh", json={"refresh_token": first["refresh_token"]}).json()
    assert second["refresh_token"] != first["refresh_token"] and second["family"] == first["family"]
    assert api.get("/api/account/me", headers=bearer(first)).status_code == 401
    assert api.get("/api/account/me", headers=bearer(second)).status_code == 200
    assert api.post("/api/account/refresh", json={"refresh_token": first["refresh_token"]}).status_code == 401
    assert api.get("/api/account/me", headers=bearer(second)).status_code == 401
    assert api.post("/api/account/refresh", json={"refresh_token": second["refresh_token"]}).status_code == 401
    assert api.get("/api/account/me", headers=bearer(other)).status_code == 200
    assert api.post("/api/account/refresh", json={}).status_code == 401
    sql("UPDATE sessions SET issued_at = issued_at - interval '31 days'")
    assert api.post("/api/account/refresh", json={"refresh_token": other["refresh_token"]}).status_code == 401


def test_a_browser_gets_the_refresh_token_as_a_protected_cookie(api):
    owner(api)
    answer = api.post("/api/account/login", json={"login": "owner@example.org", "password": PASSWORD, "cookie": True})
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert "path=/api/account/refresh" in cookie and "refresh_token" not in answer.json()
    raw = answer.headers["set-cookie"].split("av_refresh=")[1].split(";")[0]
    renewed = api.post("/api/account/refresh", headers={"Cookie": f"av_refresh={raw}"})
    assert renewed.status_code == 200 and "refresh_token" not in renewed.json()


def test_sessions_can_be_listed_and_ended(api):
    first = owner(api)
    second = api.post("/api/account/login", json={"login": "owner@example.org", "password": PASSWORD}).json()
    listed = api.get("/api/account/sessions", headers=bearer(first)).json()
    assert {s["id"] for s in listed} == {first["family"], second["family"]}
    assert [s["current"] for s in listed if s["id"] == first["family"]] == [True]
    assert api.delete(f"/api/account/sessions/{second['family']}", headers=bearer(first)).status_code == 200
    assert api.get("/api/account/me", headers=bearer(second)).status_code == 401
    assert api.post("/api/account/logout", headers=bearer(first)).status_code == 200
    assert api.get("/api/account/me", headers=bearer(first)).status_code == 401
    assert api.get("/api/account/me").status_code == 401


def test_two_step_codes(api, monkeypatch):
    tokens = owner(api)
    setup = api.post("/api/account/totp/setup", headers=bearer(tokens)).json()
    assert setup["secret"] in setup["url"]
    assert setup["secret"] not in sql("SELECT totp_secret FROM accounts")[0]["totp_secret"]
    assert api.post("/api/account/totp/enable", json={"code": "000000x"}, headers=bearer(tokens)).status_code == 400
    code = passwords.totp_code(setup["secret"])
    assert api.post("/api/account/totp/enable", json={"code": code}, headers=bearer(tokens)).status_code == 200
    assert api.post("/api/account/totp/setup", headers=bearer(tokens)).status_code == 409
    api.fresh()
    body = {"login": "owner@example.org", "password": PASSWORD}
    assert api.post("/api/account/login", json=body).json()["detail"]["error"] == "totp_required"
    assert api.post("/api/account/login", json={**body, "totp": "000000x"}).json()["detail"]["error"] == "invalid_totp"
    assert api.post("/api/account/login", json={**body, "totp": passwords.totp_code(setup["secret"])}).status_code == 200
    off = api.post("/api/account/totp/disable", json={"password": PASSWORD, "code": passwords.totp_code(setup["secret"])},
                   headers=bearer(tokens))
    assert off.status_code == 200
    assert api.post("/api/account/login", json=body).status_code == 200


def test_the_app_signs_in_through_the_browser(api):
    browser = owner(api)
    started = api.post("/api/account/device/code").json()
    assert started["user_code"] in started["verification_uri"]
    pending = api.post("/api/account/device/token", json={"device_code": started["device_code"]})
    assert pending.json()["detail"]["error"] == "authorization_pending"
    assert api.post("/api/account/device/approve", json={"user_code": "ZZZZ-ZZZZ"},
                    headers=bearer(browser)).status_code == 404
    assert api.post("/api/account/device/approve", json={"user_code": started["user_code"].lower()},
                    headers=bearer(browser)).status_code == 200
    app = api.post("/api/account/device/token", json={"device_code": started["device_code"]}).json()
    assert app["family"] != browser["family"]
    assert api.get("/api/account/me", headers=bearer(app)).status_code == 200
    gone = api.post("/api/account/device/token", json={"device_code": started["device_code"]})
    assert gone.json()["detail"]["error"] == "expired_token"


def test_an_invitation_mail_creates_a_verified_member(api, inbox):
    boss = owner(api)
    assert api.post("/api/account/invites", json={"email": "mate@example.org", "role": "root"},
                    headers=bearer(boss)).status_code == 422
    made = api.post("/api/account/invites", json={"email": "mate@example.org", "locale": "de"}, headers=bearer(boss))
    assert made.status_code == 200 and "code" not in made.json()
    deliver(api)
    code = link_token(inbox, "mate@example.org")
    assert "Join the workspace" in api.get("/api/account/confirm", params={"purpose": "invite", "token": code}).text
    wrong = api.post("/api/account/confirm", data={"purpose": "invite", "token": code, "email": "x@example.org",
                                                   "password": PASSWORD})
    assert wrong.status_code == 400
    joined = api.post("/api/account/confirm", data={"purpose": "invite", "token": code, "email": "mate@example.org",
                                                    "password": PASSWORD})
    assert joined.status_code == 200, joined.text
    api.fresh()
    mate = api.post("/api/account/login", json={"login": "mate@example.org", "password": PASSWORD}).json()
    assert api.get("/api/account/me", headers=bearer(mate)).json()["email_verified"] is True


def test_a_signed_in_account_can_join_with_a_code_and_switch(api):
    boss = owner(api)
    code = api.post("/api/account/invites", json={}, headers=bearer(boss)).json()["code"]
    assert api.post("/api/account/join", json={"code": code}, headers=bearer(boss)).status_code == 200
    assert api.post("/api/account/join", json={"code": "nope"}, headers=bearer(boss)).status_code == 400
    spaces = api.get("/api/account/workspaces", headers=bearer(boss)).json()
    assert len(spaces) == 1 and spaces[0]["current"]
    switched = api.post("/api/account/workspaces/switch", json={"workspace": spaces[0]["id"]}, headers=bearer(boss))
    assert switched.status_code == 200
    assert api.get("/api/account/me", headers=bearer(boss)).status_code == 401
    assert api.post("/api/account/workspaces/switch", json={"workspace": "other"},
                    headers=bearer(switched.json())).status_code == 404


def test_cloud_accounts_get_their_own_workspace_and_stay_apart(api, inbox, monkeypatch):
    monkeypatch.setenv("AV_EDITION", "cloud")
    for email in ("a@example.org", "b@example.org"):
        api.fresh()
        assert api.post("/api/account/signup", json={"email": email, "password": PASSWORD}).json() == {"status": "check_email"}
    repeat = api.post("/api/account/signup", json={"email": "a@example.org", "password": PASSWORD})
    assert repeat.json() == {"status": "check_email"}
    assert deliver(api) == 3
    api.fresh()
    a, b = (api.post("/api/account/login", json={"login": e, "password": PASSWORD}).json()
            for e in ("a@example.org", "b@example.org"))
    assert a["workspace"] != b["workspace"]
    assert api.get("/api/account/me", headers=bearer(a)).json()["workspaces"][0]["plan"] == "private"
    assert api.post("/api/account/invites", json={"email": "c@example.org"}, headers=bearer(a)).status_code == 403
    monkeypatch.delenv("AV_SMTP_HOST")
    assert api.post("/api/account/signup", json={"email": "c@example.org", "password": PASSWORD}).status_code == 503


def test_github_sign_in_takes_over_an_unproven_address(api, monkeypatch):
    stale = owner(api)
    monkeypatch.setenv("AV_GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("AV_GITHUB_CLIENT_SECRET", "secret")
    assert api.get("/api/account/options").json()["oauth"] == ["github"]
    assert api.get("/api/account/oauth/google/start").status_code == 404
    start = api.get("/api/account/oauth/github/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]

    async def identify(provider, code, verifier, redirect_uri):
        return "42", "owner@example.org"

    monkeypatch.setattr(oauth_login, "identify", identify)
    path = "/api/account/oauth/github/callback"
    assert api.get(path, params={"state": "forged", "code": "c"}, follow_redirects=False).status_code == 400
    done = api.get(path, params={"state": state, "code": "c"}, headers={"Cookie": f"av_oauth_state={state}"},
                   follow_redirects=False)
    assert done.status_code == 302, done.text
    once = parse_qs(urlsplit(done.headers["location"]).query)["oauth"][0]
    assert api.get("/api/account/me", headers=bearer(stale)).status_code == 401
    api.fresh()
    assert api.post("/api/account/login", json={"login": "owner@example.org", "password": PASSWORD}).status_code == 401
    signed_in = api.post("/api/account/oauth/exchange", json={"code": once}).json()
    assert api.get("/api/account/me", headers=bearer(signed_in)).json()["email_verified"] is True
    assert api.post("/api/account/oauth/exchange", json={"code": once}).status_code == 400


def test_export_and_deletion_after_fourteen_days(api):
    boss = owner(api)
    code = api.post("/api/account/invites", json={}, headers=bearer(boss)).json()["code"]
    api.post("/api/account/signup", json={"username": "ann", "password": PASSWORD, "code": code})
    data = api.get("/api/account/export", headers=bearer(boss)).json()
    assert data["account"]["email"] == "owner@example.org" and data["workspaces"] and "password_hash" not in str(data)
    stuck = api.post("/api/account/delete", json={"password": PASSWORD}, headers=bearer(boss))
    assert stuck.status_code == 409
    assert api.post("/api/account/delete", json={"password": "wrong password"}, headers=bearer(boss)).status_code == 401
    api.fresh()
    ann = api.post("/api/account/login", json={"login": "ann", "password": PASSWORD}).json()
    assert api.post("/api/account/delete", json={"password": PASSWORD}, headers=bearer(ann)).status_code == 200
    assert api.get("/api/account/me", headers=bearer(ann)).status_code == 401
    api.post("/api/account/login", json={"login": "ann", "password": PASSWORD})  # signing in keeps the account
    assert sql("SELECT deletion_requested_at FROM accounts WHERE username = 'ann'")[0][0] is None
    api.fresh()
    ann = api.post("/api/account/login", json={"login": "ann", "password": PASSWORD}).json()
    api.post("/api/account/delete", json={"password": PASSWORD}, headers=bearer(ann))

    async def purge(days):
        from python.av_server.database import system_session_factory
        from python.av_server.models import utcnow_naive

        async with system_session_factory() as session:
            session.info["bypass_rls"] = True
            return await accounts.purge_due_accounts(session, utcnow_naive() + timedelta(days=days))

    assert api.portal.call(purge, 13) == 0
    assert api.portal.call(purge, 15) == 1
    assert not sql("SELECT 1 FROM accounts WHERE username = 'ann'")


def test_sso_options_show_a_workspaces_providers_by_name(api):
    assert api.get("/api/account/sso-options", params={"workspace": "nothing"}).json() == []

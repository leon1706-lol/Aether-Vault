"""Every refusal of the account routes, the GitHub and Google exchange, and mail delivery problems."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import asyncio
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from test_accounts import PASSWORD, api, bearer, deliver, inbox, link_token, owner, sql  # noqa: F401
from test_server import client, db, server_module, tenancy_enforced  # noqa: F401
from python.av_areas.accounts.server import accounts  # noqa: E402
from python.av_server import mailer, oauth_login  # noqa: E402

DEFAULT = "00000000-0000-0000-0000-000000000001"


def error(response) -> str:
    detail = response.json()["detail"]
    return detail["error"] if isinstance(detail, dict) else detail


def login(api, who, password=PASSWORD):
    api.fresh()
    return api.post("/api/account/login", json={"login": who, "password": password})


def test_membership_refusals_and_rejoining(api, monkeypatch):
    boss = owner(api, email=None)
    code = api.post("/api/account/invites", json={"max_uses": 5}, headers=bearer(boss)).json()["code"]
    api.fresh()
    assert api.post("/api/account/signup",
                    json={"username": "ann", "password": PASSWORD, "code": code}).status_code == 200
    sql("UPDATE users SET deleted_at = now(), status = 'suspended' WHERE username = 'ann'")
    ann_account = sql("SELECT id FROM accounts WHERE username = 'ann'")[0][0]
    assert login(api, "ann").status_code == 403  # removed and no other workspace
    sql(f"UPDATE accounts SET suspended_at = now() WHERE id = '{ann_account}'")
    assert error(login(api, "ann")) == "account_suspended"
    sql(f"UPDATE accounts SET suspended_at = NULL WHERE id = '{ann_account}'")

    async def rejoin():
        from python.av_server.database import system_session_factory
        from python.av_server.models import DBAccount

        async with system_session_factory() as session:
            session.info["bypass_rls"] = True
            account = await session.get(DBAccount, ann_account)
            await accounts.add_member(session, account, DEFAULT, "maintainer")
            await session.commit()

    api.portal.call(rejoin)
    ann = login(api, "ann").json()
    assert ann["workspace"] == DEFAULT
    assert error(api.post("/api/account/invites", json={}, headers=bearer(ann))) == "scope_denied"

    async def gone(*a, **k):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(accounts.cache._client, "publish", gone)
    assert api.post("/api/account/logout", headers=bearer(ann)).status_code == 200


def test_invites_and_signup_refuse_what_they_cannot_do(api, inbox, monkeypatch):
    boss = owner(api)
    head = bearer(boss)
    api.fresh()
    assert error(api.post("/api/account/signup", json={"email": "x@example.org", "username": "a b",
                                                       "password": PASSWORD})) == "invalid_field"
    for uses in (0, 101, True, "2"):
        api.fresh()
        assert error(api.post("/api/account/invites", json={"max_uses": uses}, headers=head)) == "invalid_field"
    api.post("/api/account/invites", json={"email": "mate@example.org"}, headers=head)
    deliver(api)
    code = link_token(inbox, "mate@example.org")
    api.fresh()
    assert error(api.post("/api/account/signup", json={"email": "other@example.org", "password": PASSWORD,
                                                       "code": code})) == "invalid_or_expired_invite"
    api.fresh()
    assert error(api.post("/api/account/join", json={"code": code}, headers=head)) == "invalid_or_expired_invite"
    api.fresh()
    mate = api.post("/api/account/signup", json={"email": "mate@example.org", "password": PASSWORD, "code": code})
    assert mate.status_code == 200
    again = api.post("/api/account/invites", json={"email": "mate@example.org"}, headers=head)
    assert again.status_code in (200, 403)
    if again.status_code == 200:
        deliver(api)
        wrong = api.post("/api/account/confirm", data={"purpose": "invite", "email": "mate@example.org",
                                                       "token": link_token(inbox, "mate@example.org"),
                                                       "password": "not the password"})
        assert wrong.status_code == 401
    monkeypatch.delenv("AV_SMTP_HOST")
    api.fresh()
    assert error(api.post("/api/account/invites", json={"email": "z@example.org"}, headers=head)) == "email_not_configured"
    assert error(api.post("/api/account/email/change", json={"email": "z@example.org", "password": PASSWORD},
                          headers=head)) == "email_not_configured"


def test_an_admin_cannot_invite_above_themselves(api):
    boss = owner(api, email=None)
    code = api.post("/api/account/invites", json={"role": "admin"}, headers=bearer(boss)).json()["code"]
    api.fresh()
    api.post("/api/account/signup", json={"username": "ada", "password": PASSWORD, "code": code})
    ada = login(api, "ada").json()
    assert error(api.post("/api/account/invites", json={"role": "owner"}, headers=bearer(ada))) == "grant_exceeds_creator"


def test_links_for_an_address_that_has_since_changed(api, inbox):
    owner(api)
    deliver(api)
    verify = link_token(inbox, "owner@example.org")
    api.fresh()
    api.post("/api/account/password/forgot", json={"email": "owner@example.org"})
    deliver(api)
    reset = link_token(inbox, "owner@example.org")
    boss = login(api, "owner@example.org").json()
    api.fresh()
    api.post("/api/account/email/change", json={"email": "next@example.org", "password": PASSWORD},
             headers=bearer(boss))
    deliver(api)
    change = link_token(inbox, "next@example.org")
    sql("UPDATE accounts SET email = 'moved@example.org'")
    assert error(api.post("/api/account/verify-email", json={"token": verify})) == "invalid_or_expired_token"
    api.fresh()
    assert error(api.post("/api/account/password/reset",
                          json={"token": reset, "password": PASSWORD})) == "invalid_or_expired_token"
    sql("INSERT INTO accounts (id, email, locale, created_at) VALUES ('other', 'next@example.org', 'en', now())")
    api.fresh()
    assert api.post("/api/account/confirm", data={"purpose": "change", "token": change}).status_code == 400
    assert api.post("/api/account/confirm", data={"purpose": "nope", "token": "x"}).status_code == 400


def test_two_step_and_deletion_refusals(api, inbox, monkeypatch):
    boss = owner(api)
    head = bearer(boss)
    monkeypatch.setenv("AV_SECRET_KEY", "")
    assert error(api.post("/api/account/totp/setup", headers=head)) == "secret_key_missing"
    monkeypatch.setenv("AV_SECRET_KEY", "test-secret-key")
    api.fresh()
    assert error(api.post("/api/account/totp/disable", json={"password": "wrong password!", "code": "1"},
                          headers=head)) == "invalid_credentials"
    sql("UPDATE accounts SET platform_role = 'admin'")
    monkeypatch.setenv("AV_EDITION", "cloud")
    api.fresh()
    assert error(api.post("/api/account/totp/disable", json={}, headers=head)) == "two_step_required_for_staff"
    monkeypatch.delenv("AV_EDITION")
    api.fresh()
    assert error(api.post("/api/account/delete", json={"password": "wrong password!"},
                          headers=head)) == "invalid_credentials"
    code = api.post("/api/account/invites", json={"role": "owner"}, headers=head).json()["code"]
    api.fresh()
    api.post("/api/account/signup", json={"username": "second", "password": PASSWORD, "code": code})
    api.fresh()
    assert api.post("/api/account/delete", json={"password": PASSWORD}, headers=head).status_code == 200
    assert deliver(api) >= 1



def oauth(api, monkeypatch, identify, provider="github", cookie=True, saved=None):
    monkeypatch.setenv(f"AV_{provider.upper()}_CLIENT_ID", "id")
    monkeypatch.setenv(f"AV_{provider.upper()}_CLIENT_SECRET", "secret")
    monkeypatch.setattr(oauth_login, "identify", identify)
    api.fresh()
    start = api.get(f"/api/account/oauth/{provider}/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    return api.get(f"/api/account/oauth/{saved or provider}/callback", params={"state": state, "code": "c"},
                   headers={"Cookie": f"av_oauth_state={state}"} if cookie else {}, follow_redirects=False)


def who(subject, email):
    async def identify(provider, code, verifier, redirect_uri):
        return subject, email

    return identify


def test_a_sign_in_keeps_sixteen_characters_of_the_device_code_for_ten_minutes(api, monkeypatch):
    monkeypatch.setenv("AV_GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("AV_GITHUB_CLIENT_SECRET", "secret")
    api.fresh()
    kept, real = [], accounts.cache._client.set

    async def keep(key, value, **kwargs):
        kept.append((value, kwargs))
        return await real(key, value, **kwargs)

    monkeypatch.setattr(accounts.cache._client, "set", keep)
    api.get("/api/account/oauth/github/start", params={"user_code": "ABCD-EFGH-JKLM-NPQR"}, follow_redirects=False)
    assert [(json.loads(value)["user_code"], kwargs) for value, kwargs in kept] == [("ABCD-EFGH-JKLM-N", {"ex": 600})]


def test_oauth_accounts(api, inbox, monkeypatch):
    refused = oauth(api, monkeypatch, who("1", "new@example.org"))
    assert error(refused) == "invite_required"

    async def nope(provider, code, verifier, redirect_uri):
        raise oauth_login.OAuthError("not verified")

    assert error(oauth(api, monkeypatch, nope)) == "sign_in_refused"
    monkeypatch.setenv("AV_GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("AV_GOOGLE_CLIENT_SECRET", "secret")
    assert error(oauth(api, monkeypatch, nope, saved="google")) == "sign_in_expired"
    monkeypatch.setenv("AV_EDITION", "cloud")
    first = oauth(api, monkeypatch, who("1", "new@example.org"))
    assert first.status_code == 302
    once = parse_qs(urlsplit(first.headers["location"]).query)["oauth"][0]
    assert oauth(api, monkeypatch, who("1", "renamed@example.org")).status_code == 302  # known by subject
    assert sql("SELECT count(*) FROM accounts")[0][0] == 1
    sql("DELETE FROM account_identities")
    sql("DELETE FROM sessions")
    sql("DELETE FROM users WHERE account_id IS NOT NULL")
    sql("UPDATE email_tokens SET account_id = NULL WHERE purpose = 'oauth_login'")
    api.fresh()
    assert error(api.post("/api/account/oauth/exchange", json={"code": once})) == "invalid_or_expired_token"


class Fake:
    def __init__(self, answers):
        self.answers, self.closed = answers, False

    async def post(self, url, **kwargs):
        return SimpleNamespace(json=lambda: self.answers["token"])

    async def get(self, url, **kwargs):
        return SimpleNamespace(json=lambda: self.answers[url.rsplit("/", 1)[1]])

    async def aclose(self):
        self.closed = True


def identify(name, answers, monkeypatch=None):
    fake = Fake(answers)
    return asyncio.run(oauth_login.identify(oauth_login.PROVIDERS[name], "c", "v", "http://x", client=fake))


def test_only_verified_addresses_are_taken_from_a_provider(monkeypatch):
    token = {"access_token": "t"}
    good = {"token": token, "userinfo": {"sub": "7", "email": "A@Example.org", "email_verified": True}}
    assert identify("google", good) == ("7", "a@example.org")
    with pytest.raises(oauth_login.OAuthError, match="not verified"):
        identify("google", {"token": token, "userinfo": {"sub": "7", "email": "a@example.org"}})
    emails = [{"email": "B@example.org", "primary": True, "verified": True}]
    assert identify("github", {"token": token, "user": {"id": 9}, "emails": emails}) == ("9", "b@example.org")
    with pytest.raises(oauth_login.OAuthError, match="no verified primary"):
        identify("github", {"token": token, "user": {"id": 9}, "emails": {"message": "no"}})
    with pytest.raises(oauth_login.OAuthError, match="did not accept"):
        identify("github", {"token": {}})
    own = Fake({"token": {}})
    monkeypatch.setattr(oauth_login.httpx, "AsyncClient", lambda **kw: own)
    with pytest.raises(oauth_login.OAuthError):
        asyncio.run(oauth_login.identify(oauth_login.PROVIDERS["github"], "c", "v", "http://x"))
    assert own.closed


def test_mail_delivery_failures_are_retried_later(api, inbox, monkeypatch):
    owner(api)
    monkeypatch.setenv("AV_SMTP_PORT", "1")
    assert deliver(api) == 0
    row = sql("SELECT attempts, last_error, send_after > now() FROM email_outbox")[0]
    assert row[0] == 1 and row[1] and row[2]
    monkeypatch.delenv("AV_SMTP_HOST")
    assert deliver(api) == 0
    with pytest.raises(mailer.MailNotConfigured):
        mailer._send("a@example.org", "s", "b")


def test_mail_over_tls_with_a_login(monkeypatch):
    seen = []

    class Smtp:
        def __init__(self, *a, **k):
            seen.append(("connect", a[:2], sorted(k)))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            seen.append(("starttls",))

        def login(self, user, password):
            seen.append(("login", user))

        def send_message(self, message):
            seen.append(("send", message["From"]))

    monkeypatch.setattr(mailer.smtplib, "SMTP", Smtp)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", Smtp)
    for name, value in {"AV_SMTP_HOST": "mail", "AV_SMTP_PORT": "587", "AV_SMTP_USER": "u",
                        "AV_SMTP_FROM": "shop@example.org"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("AV_SMTP_SECURITY", "starttls")
    mailer._send("a@example.org", "s", "b")
    monkeypatch.setenv("AV_SMTP_SECURITY", "tls")
    mailer._send("a@example.org", "s", "b")
    assert [s[0] for s in seen] == ["connect", "starttls", "login", "send", "connect", "login", "send"]


def test_a_display_name_holds_eighty_characters(api):
    api.fresh()
    body = {"email": "owner@example.org", "password": PASSWORD}
    assert error(api.post("/api/account/signup", json={**body, "display_name": "n" * 81})) == "invalid_field"
    assert api.post("/api/account/signup", json={**body, "display_name": "n" * 80}).status_code == 200


def test_an_invitation_names_its_sender_by_what_the_account_has(api, inbox):
    boss = owner(api)  # an address, but no display name and no user name
    assert api.post("/api/account/invites", json={"email": "new@example.org"}, headers=bearer(boss)).status_code == 200
    deliver(api)
    message = [body for address, body in inbox.messages if address == "new@example.org"][-1]
    assert "owner@example.org invited you" in message.replace("=\r\n", "").replace("\r\n ", " ")

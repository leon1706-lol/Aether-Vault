"""Calls to the account routes for the `av account`, `av cloud`, `av trial` and `av billing` commands."""
from __future__ import annotations

import sys
import time

from av_engine import transport
from av_engine import accounts_store
from .core import current_output_mode, fail


def call(url: str, method: str, path: str, *, token: str | None = None, json_body: dict | None = None,
         command: str = "account"):
    """One request: the JSON body, or exit through `fail` with the documented code."""
    import requests

    transport.check(url, token or json_body)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.request(method, f"{url.rstrip('/')}{path}", headers=headers, json=json_body, timeout=15)
    except Exception:
        fail(None, "unreachable_queued", f"Could not reach {url} — nothing changed.", command=command)
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code < 400:
        return body
    detail = body.get("detail") if isinstance(body, dict) else None
    info = detail if isinstance(detail, dict) else {"error": str(detail or resp.status_code)}
    error = str(info.get("error"))
    message = info.get("message") or error.replace("_", " ")
    if error == "cost_confirmation_required":
        extra, currency = info.get("extra_cents_per_month", 0), info.get("currency", "")
        message = f"This adds {extra // 100}.{extra % 100:02d} {currency} a month: repeat with --yes."
    elif error == "remove_members":
        message = f"The workspace has {info.get('members')} members; remove some first."
    elif error == "too_many_users":
        message = f"This plan allows {info.get('max_users')} users; choose {info.get('offer')}."
    if error == "plan_required":
        fail(None, "plan_required", f"Refused: {info.get('reason', message)}", command=command)
    if resp.status_code == 401 or error in ("invalid_credentials", "totp_required", "invalid_totp"):
        fail(None, "auth_failed", message, command=command, data={"reason": error})
    if resp.status_code == 403:
        fail(None, "scope_denied", message, command=command, data={"reason": error})
    fail(None, "validation", message, command=command, data={**info, "reason": error})


def account_token(name: str | None = None, command: str = "account") -> tuple[str, dict, str]:
    """(account name, entry, access token) of a signed-in server account."""
    data = accounts_store.load()
    name, entry = accounts_store.get(data, name)
    if entry["kind"] != "server" or not entry["url"]:
        fail(None, "validation", f"'{name}' is not signed in to a server: see `av account add`.", command=command)
    token = accounts_store.credential_for(entry["url"], name)
    if token is accounts_store.LOCKED:
        fail(None, "account_locked", f"'{name}' is locked: run `av account unlock {name}`.", command=command)
    if token is None:
        fail(None, "auth_failed", f"'{name}' is signed out: run `av account add {name} --url {entry['url']}`.",
             command=command)
    return name, entry, token


def device_sign_in(url: str, *, open_browser: bool, command: str = "login") -> dict:
    """The browser sign-in: show a code, wait until it is approved, return the tokens."""
    device = call(url, "POST", "/api/account/device/code", json_body={}, command=command)
    if current_output_mode() != "json":
        print(f"Open this page, sign in and confirm the code {device['user_code']}:\n\n  {device['verification_uri']}\n",
              file=sys.stderr)
    if open_browser:
        import webbrowser

        try:
            webbrowser.open(device["verification_uri"])
        except Exception:
            pass
    import requests

    deadline = time.time() + device.get("expires_in", 600)
    while time.time() < deadline:
        time.sleep(device.get("interval", 3))
        try:
            resp = requests.post(f"{url}/api/account/device/token", json={"device_code": device["device_code"]},
                                 timeout=10)
        except Exception:
            continue
        if resp.status_code == 200:
            return resp.json()
        detail = resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else None
        if isinstance(detail, dict) and detail.get("error") == "expired_token":
            break
    fail(None, "login_required", "The sign-in was not confirmed in time — try again.", command=command,
         data={"user_code": device["user_code"], "verification_uri": device["verification_uri"]})


def store_sign_in(url: str, tokens: dict, name: str | None = None) -> tuple[str, dict]:
    """Saves the tokens under `name` (default: the address the server knows) and returns (name, profile)."""
    me = call(url, "GET", "/api/account/me", token=tokens["access_token"], command="account add")
    name = name or me.get("email") or me.get("username") or "account"
    accounts_store.add(name, "server", url, login=me.get("email") or me.get("username"), workspace=tokens.get("workspace"),
                       tokens={"access": tokens["access_token"], "refresh": tokens.get("refresh_token"),
                               "expires_at": time.time() + tokens.get("expires_in", 900)})
    return name, me

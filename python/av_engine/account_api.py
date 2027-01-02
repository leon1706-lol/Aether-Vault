"""The web access to the account routes of a server or the cloud: sign-in, plan, trial and support. Refusals are
`AVError`s with the documented code."""
from __future__ import annotations

import sys
import time

from av_core.errors import AVError
from av_engine import accounts_store, transport


def _json_of(resp) -> dict:
    try:
        return resp.json()
    except ValueError:
        return {}


def call(url: str, method: str, path: str, *, token: str | None = None, json_body: dict | None = None,
         command: str = "account"):
    """One request: the JSON body, or `AVError` with the documented code. `command` is who asks, for callers that
    look at it."""
    import requests

    transport.check(url, token or json_body)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.request(method, f"{url.rstrip('/')}{path}", headers=headers, json=json_body, timeout=15)
    except Exception as exc:
        raise AVError("unreachable_queued", f"Could not reach {url} — nothing changed.") from exc
    body = _json_of(resp)
    if resp.status_code < 400:
        return body
    raise refusal(resp.status_code, body)


def refusal(status: int, body) -> AVError:
    """What the server's answer means."""
    detail = body.get("detail") if isinstance(body, dict) else None
    info = detail if isinstance(detail, dict) else {"error": str(detail or status)}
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
        return AVError("plan_required", f"Refused: {info.get('reason', message)}")
    if status == 401 or error in ("invalid_credentials", "totp_required", "invalid_totp"):
        return AVError("auth_failed", message, {"reason": error})
    if status == 403:
        return AVError("scope_denied", message, {"reason": error})
    return AVError("validation", message, {**info, "reason": error})


def account_token(name: str | None = None, command: str = "account") -> tuple[str, dict, str]:
    """(account name, entry, access token) of a signed-in server account."""
    data = accounts_store.load()
    name, entry = accounts_store.get(data, name)
    if entry["kind"] != "server" or not entry["url"]:
        raise AVError("validation", f"'{name}' is not signed in to a server: see `av account add`.")
    token = accounts_store.credential_for(entry["url"], name)
    if token is accounts_store.LOCKED:
        raise AVError("account_locked", f"'{name}' is locked: run `av account unlock {name}`.")
    if token is None:
        raise AVError("auth_failed", f"'{name}' is signed out: run `av account add {name} --url {entry['url']}`.")
    return name, entry, token


def show_code(code: str, address: str) -> None:
    print(f"Open this page, sign in and confirm the code {code}:\n\n  {address}\n", file=sys.stderr)


def _open(address: str) -> None:
    import webbrowser

    try:
        webbrowser.open(address)
    except Exception:
        pass


def device_sign_in(url: str, *, open_browser: bool, command: str = "login", announce=show_code) -> dict:
    """The browser sign-in: show a code, wait until it is approved, return the tokens. `announce(code, address)` shows
    the person what to do; None shows nothing."""
    device = call(url, "POST", "/api/account/device/code", json_body={}, command=command)
    if announce:
        announce(device["user_code"], device["verification_uri"])
    if open_browser:
        _open(device["verification_uri"])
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
    raise AVError("login_required", "The sign-in was not confirmed in time — try again.",
                  {"user_code": device["user_code"], "verification_uri": device["verification_uri"]})


def store_sign_in(url: str, tokens: dict, name: str | None = None) -> tuple[str, dict]:
    """Saves the tokens under `name` (default: the address the server knows) and returns (name, profile)."""
    me = call(url, "GET", "/api/account/me", token=tokens["access_token"], command="account add")
    name = name or me.get("email") or me.get("username") or "account"
    accounts_store.add(name, "server", url, login=me.get("email") or me.get("username"), workspace=tokens.get("workspace"),
                       tokens={"access": tokens["access_token"], "refresh": tokens.get("refresh_token"),
                               "expires_at": time.time() + tokens.get("expires_in", 900)})
    return name, me


def end_session(url: str, token: str) -> None:
    """Best effort: a server that cannot be reached ends the session on its own."""
    import requests

    try:
        if not transport.refusal(url):
            requests.post(f"{url}/api/account/logout", headers={"Authorization": f"Bearer {token}"}, timeout=10)
    except Exception:
        pass


def has_accounts(url: str) -> bool:
    import requests

    try:
        resp = requests.get(f"{url}/api/account/options", timeout=10)
        return resp.status_code == 200 and resp.json().get("enabled") is True
    except Exception:
        return False  # the sign-in that follows reports what is wrong


def post_open(url: str, path: str, body: dict) -> tuple[int, dict]:
    """A request without a sign-in, for the admin key: (status, answer) whatever the status."""
    import requests

    try:
        resp = requests.post(f"{url}{path}", json=body, timeout=30)
        answer = resp.json()
    except Exception as exc:
        raise AVError("unreachable_queued", f"Could not reach {url} — nothing changed.") from exc
    return resp.status_code, answer

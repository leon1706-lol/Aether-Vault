"""The accounts on this computer: each with its own sign-in, PIN lock and "stay signed in"."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import account_api, accounts_store
from av_engine.repo import load_config, save_config

from .. import contracts


def _signed_out(context) -> None:
    """What else has to forget this sign-in, such as AV Driver's cached rights."""
    context.extra.get("signed_out", lambda: None)()


def listing(request: contracts.Nothing, context) -> dict:
    return {"accounts": accounts_store.describe()}


def create(request: contracts.OneName, context) -> dict:
    accounts_store.add(request.name, "private")
    return {"name": request.name}


def add(request: contracts.AddAccount, context) -> dict:
    url, name = request.url.rstrip("/"), request.name
    if request.token:
        if not name:
            raise AVError("validation", "Give the account a name.")
        accounts_store.add(name, "server", url, tokens={"access": request.token})
        return {"name": name, "url": url}
    if request.login_name:
        body = {"login": request.login_name, "password": request.password}
        if request.totp:
            body["totp"] = request.totp
        tokens = account_api.call(url, "POST", "/api/account/login", json_body=body, command="account add")
    else:
        tokens = account_api.device_sign_in(url, open_browser=request.open_browser, command="account add",
                                            announce=context.extra.get("announce"))
    name, _ = account_api.store_sign_in(url, tokens, name)
    return {"name": name, "url": url}


def use(request: contracts.UseAccount, context) -> dict:
    accounts_store.get(accounts_store.load(), request.name)
    if request.here:
        repo_root = context.root or context.extra.get("repo", lambda: None)()
        if repo_root is None:
            raise AVError("not_a_repo", "Run this inside a repository.")
        cfg = load_config(repo_root)
        cfg["account"] = request.name
        save_config(repo_root, cfg)
    else:
        accounts_store.use(request.name)
    return {"name": request.name, "here": request.here}


def remove(request: contracts.OneName, context) -> dict:
    data = accounts_store.load()
    name, entry = accounts_store.get(data, request.name)
    if entry["kind"] == "server" and not accounts_store.is_locked(name, entry):
        try:
            token = accounts_store.credential_for(entry["url"], name)
            if token:
                account_api.end_session(entry["url"], token)
        except Exception:
            pass  # offline: the session ends on its own
    accounts_store.remove(name)
    _signed_out(context)
    return {"name": name}


def lock(request: contracts.MaybeName, context) -> dict:
    name = accounts_store.lock(request.name)
    _signed_out(context)
    return {"name": name}


def unlock(request: contracts.Unlock, context) -> dict:
    return {"name": accounts_store.unlock(request.name, request.pin)}


def set_pin(request: contracts.SetPin, context) -> dict:
    accounts_store.set_pin(request.name, request.pin, request.old)
    return {"name": request.name}


def stay_signed_in(request: contracts.StaySignedIn, context) -> dict:
    accounts_store.set_stay_signed_in(request.name, request.stay, request.pin)
    return {"name": request.name, "stay_signed_in": request.stay}

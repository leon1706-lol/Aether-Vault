"""Signing in to a registry from this computer, signing out, and who the registry thinks this is.

`context.extra["announce"](code, address)` shows the code of an account sign-in, and
`context.extra["announce_sso"](address, code)` that of a sign-in through the registry's own provider."""
from __future__ import annotations

import time

from av_core.errors import AVError
from av_engine import account_api, accounts_store, session_store, sso, transport
from av_engine.repo import load_config, resolve_remote

from .. import contracts

LOCAL_URL = "http://localhost:8000"


def _repo(context):
    return context.root or context.extra.get("repo", lambda: None)()


def _url(request_url: str | None, context) -> str:
    if request_url:
        return request_url.rstrip("/")
    repo_root = _repo(context)
    if repo_root is not None:
        return load_config(repo_root).get("remote_url", "")
    return LOCAL_URL


def _account_login(url: str, request: contracts.Login, context) -> dict:
    tokens = account_api.device_sign_in(url, open_browser=request.open_browser, announce=context.extra.get("announce"))
    name, me = account_api.store_sign_in(url, tokens)
    return {"url": url, "username": me.get("email") or me.get("username"), "account": name}


def _only_provider(url: str) -> str | None:
    providers = sso.oidc_providers(url)
    if providers is None:
        return None
    if len(providers) > 1:
        raise AVError("validation", "Multiple SSO providers are configured -- pass --provider. "
                                    f"Available: {', '.join(p['id'] for p in providers)}")
    if not providers:
        raise AVError("validation", "No OIDC SSO provider is configured on this registry. "
                                    "An admin must run `av idp add` first.")
    return providers[0]["id"]


def login(request: contracts.Login, context) -> dict:
    url, provider_id = _url(request.url, context), request.provider_id
    if not provider_id:
        if account_api.has_accounts(url):
            return _account_login(url, request, context)
        provider_id = _only_provider(url)

    device = sso.device_code(url, provider_id)
    address = device["verification_uri_complete"]
    context.extra.get("announce_sso", lambda address, code: None)(address, device["user_code"])
    if request.open_browser:
        import webbrowser

        try:
            webbrowser.open(address)
        except Exception:
            pass

    token = sso.wait_for_token(url, device)
    if token is None:
        raise AVError("login_required", "Login was not completed in time -- run `av login` again.",
                      {"verification_uri_complete": address, "user_code": device["user_code"]})
    who = sso.identity(url, token)
    session_store.save_session(token=token, url=url, username=who.get("username"), provider_id=provider_id,
                               tenant_id=who.get("tenant_id"), expires_at=time.time() + 8 * 3600)
    return {"url": url, "username": who.get("username")}


def logout(request: contracts.Nothing, context) -> dict:
    session_store.clear_session()
    if accounts_store.exists():
        accounts_store.sign_out()
    context.extra.get("signed_out", lambda: None)()
    return {"logged_out": True}


def whoami(request: contracts.Nothing, context) -> dict:
    """The identity and, beside it, the registry that gave it (`context.extra["seen"](url)`)."""
    repo_root = _repo(context)
    if repo_root is not None:
        url, token = resolve_remote(repo_root, load_config(repo_root))
    else:
        session = session_store.load_session()
        url = session["url"] if session else LOCAL_URL
        token = session["token"] if session else None
    transport.check(url, token)
    result = sso.whoami(url, token)
    context.extra.get("seen", lambda url: None)(url)
    return result

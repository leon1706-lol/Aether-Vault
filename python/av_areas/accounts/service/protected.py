"""Protected mode: the owner's shared token and the per-user tokens in the server's `.env` file.

The command gives `context.extra["server"]`, the local server's files and process: `read(key)`, `write(value, key)`
and `restart()`."""
from __future__ import annotations

import datetime
import json
import secrets

from av_engine.callsite import repository
from av_engine.repo import load_config, save_config

from .. import contracts, rules

class UsersFileError(RuntimeError):
    """The per-user map in `.env` is broken and has to be fixed by hand."""


USERS = "AV_AUTH_USERS"
TOKEN = "AV_API_TOKEN"


def _server(context):
    return context.extra["server"]


def _new_token(context, repo_root, token: str | None) -> str:
    """Writes the shared token to `.env` and this repository's config, then restarts the server."""
    token = token or secrets.token_urlsafe(32)
    server = _server(context)
    server.write(token, TOKEN)
    cfg = load_config(repo_root)
    cfg["remote_api_token"] = token
    save_config(repo_root, cfg)
    server.restart()
    return token


def set_token(request: contracts.SetToken, context) -> dict:
    return {"token": _new_token(context, repository(context), request.token)}


def clear(request: contracts.Nothing, context) -> dict:
    repo_root = repository(context)
    server = _server(context)
    server.write(None, TOKEN)
    cfg = load_config(repo_root)
    cfg.pop("remote_api_token", None)
    save_config(repo_root, cfg)
    server.restart()
    return {"cleared": True}


def read_users(server) -> dict:
    """The per-user map of `.env`; empty when unset. A value is a token, or {"token", "expires_at", "scopes"}."""
    raw = server.read(USERS)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise UsersFileError("AV_AUTH_USERS in .env is not valid JSON — fix or remove that line by hand.") from None
    if not isinstance(parsed, dict):
        raise UsersFileError("AV_AUTH_USERS must be a JSON object of {username: token}.")
    return {str(k): v for k, v in parsed.items()}


def write_users(server, users: dict) -> None:
    """An empty map removes the line (back to the shared token only)."""
    server.write(json.dumps(users) if users else None, USERS)


def token_of(value) -> str:
    return value["token"] if isinstance(value, dict) else str(value)


def expiry_of(value) -> str | None:
    return value.get("expires_at") if isinstance(value, dict) else None


def scopes_of(value) -> list[str] | None:
    """The declared scopes, or None when unrestricted."""
    if isinstance(value, dict):
        scopes = value.get("scopes")
        if isinstance(scopes, list) and scopes:
            return scopes
    return None


def rotate(request: contracts.RotateToken, context) -> dict:
    repo_root = repository(context)
    token = secrets.token_urlsafe(32)
    if not request.username:
        _new_token(context, repo_root, token)
        return {"user": None, "token": token}
    server = _server(context)
    users = read_users(server)
    if request.username not in users:
        return {"user": request.username, "token": None}
    # a rotate swaps the credential, not the user's expiry
    expires = expiry_of(users[request.username])
    users[request.username] = {"token": token, "expires_at": expires} if expires else token
    write_users(server, users)
    server.restart()
    return {"user": request.username, "token": token}


def state(request: contracts.Nothing, context) -> dict:
    token = load_config(repository(context)).get("remote_api_token")
    return {"configured": bool(token), "masked_token": rules.masked_token(token) if token else None}


def add_user(request: contracts.AddTokenUser, context) -> dict:
    repository(context)
    token = request.token or secrets.token_urlsafe(32)
    server = _server(context)
    users = read_users(server)
    if request.name in users:
        return {"name": request.name, "added": False, "reason": "already_exists"}
    expires_at = None
    if request.expires_in_days is not None:
        expires_at = (datetime.datetime.now(datetime.timezone.utc)
                      + datetime.timedelta(days=request.expires_in_days)).isoformat()
    scopes = sorted(set(request.scopes)) if request.scopes else None
    if expires_at is not None or scopes:
        value: dict = {"token": token}
        if expires_at is not None:
            value["expires_at"] = expires_at
        if scopes:
            value["scopes"] = scopes
    else:
        value = token
    users[request.name] = value
    write_users(server, users)
    server.restart()
    return {"name": request.name, "added": True, "token": token, "expires_at": expires_at, "scopes": scopes}


def list_users(request: contracts.Nothing, context) -> dict:
    users = read_users(_server(context))
    return {"users": [{"name": name, "masked_token": rules.masked_token(token_of(value)),
                       "expires_at": expiry_of(value), "scopes": scopes_of(value)}
                      for name, value in sorted(users.items())]}


def remove_user(request: contracts.OneName, context) -> dict:
    repository(context)
    server = _server(context)
    users = read_users(server)
    if request.name not in users:
        return {"name": request.name, "removed": False, "reason": "not_found"}
    del users[request.name]
    write_users(server, users)
    server.restart()
    return {"name": request.name, "removed": True}


def doctor(request: contracts.Nothing, context) -> dict:
    """Read only: is a token set, is the server there, does it take the token, does the user map parse."""
    from av_engine.client import AuthenticationError, VaultClient

    cfg = load_config(repository(context))
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, fix: str | None = None) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix})

    token = cfg.get("remote_api_token")
    check("token_configured", bool(token),
          "A token is configured for this repo." if token else "No token configured (Anonymous mode).",
          None if token else "av auth set-token <token>")
    remote_url = cfg.get("remote_url", "")
    client = VaultClient(remote_url, token)
    reachable = client.server_available()
    check("server_reachable", reachable, f"{remote_url} reachable." if reachable else f"{remote_url} unreachable.",
          None if reachable else "Start the registry (docker compose up -d) or fix remote_url (av config --remote-url)")
    if token and reachable:
        try:
            client.fetch_all_refs()
            check("token_authenticates", True, "Token was accepted by the server.")
        except AuthenticationError:
            check("token_authenticates", False, "Token was REJECTED by the server (401).",
                  "av auth set-token <the-current-token>, or av auth rotate to mint a new one")
    elif token:
        check("token_authenticates", False, "Could not check — server unreachable.", None)
    try:
        raw = _server(context).read(USERS)
        if raw:
            json.loads(raw)
            check("auth_users_parses", True, "AV_AUTH_USERS is valid JSON.")
        else:
            check("auth_users_parses", True, "AV_AUTH_USERS not set (owner-secret-only mode).")
    except ValueError:
        check("auth_users_parses", False, "AV_AUTH_USERS in .env is not valid JSON.",
              "Fix or remove the AV_AUTH_USERS line in .env by hand.")
    return {"checks": checks, "healthy": all(c["ok"] for c in checks)}

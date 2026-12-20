"""Named remotes over a repo config dict. `origin` is the repo's own `remote_url`
(read transparently, so configs written before `av remote` keep working); every other
remote lives in `cfg["remotes"][name] = {"url": ..., "token"?: ...}`. Pure: callers load
and save the config.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

ORIGIN = "origin"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class RemoteConfigError(ValueError):
    """A remote operation the config cannot honour (message is the one-line reason)."""


def check_name(name: str) -> str:
    if not _NAME.match(name or ""):
        raise RemoteConfigError(f"invalid remote name {name!r}: use letters, digits, . _ - (max 64)")
    return name


def check_url(url: str) -> str:
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise RemoteConfigError(f"invalid remote URL {url!r}: expected http(s)://host[:port]")
    return url.rstrip("/")


def list_remotes(cfg: dict) -> dict[str, dict]:
    """{name: {"url": ...}} with `origin` first; origin is `remote_url` unless a `remotes`
    entry of that name overrides nothing (it cannot: `add origin` is refused)."""
    out: dict[str, dict] = {ORIGIN: {"url": cfg["remote_url"]}} if cfg.get("remote_url") else {}
    for name in sorted(cfg.get("remotes") or {}):
        out[name] = {"url": cfg["remotes"][name]["url"]}
    return out


def get_remote(cfg: dict, name: str) -> dict:
    remotes = list_remotes(cfg)
    if name not in remotes:
        raise RemoteConfigError(f"no remote named '{name}'")
    return {"name": name, **remotes[name]}


def add_remote(cfg: dict, name: str, url: str) -> dict:
    if name == ORIGIN and not cfg.get("remote_url"):
        return {**cfg, "remote_url": check_url(url)}
    check_name(name)
    url = check_url(url)
    if name in list_remotes(cfg):
        raise RemoteConfigError(f"remote '{name}' already exists: use `av remote set-url {name} URL`")
    out = dict(cfg)
    out["remotes"] = {**(cfg.get("remotes") or {}), name: {"url": url}}
    return out


def remove_remote(cfg: dict, name: str) -> dict:
    if name == ORIGIN:
        raise RemoteConfigError("origin is the repo's own registry and cannot be removed: use `av remote set-url origin URL`")
    get_remote(cfg, name)
    out = dict(cfg)
    out["remotes"] = {k: v for k, v in (cfg.get("remotes") or {}).items() if k != name}
    return out


def rename_remote(cfg: dict, old: str, new: str) -> dict:
    if old == ORIGIN:
        raise RemoteConfigError("origin cannot be renamed")
    check_name(new)
    get_remote(cfg, old)
    if new in list_remotes(cfg):
        raise RemoteConfigError(f"remote '{new}' already exists")
    remotes = dict(cfg.get("remotes") or {})
    remotes[new] = remotes.pop(old)
    return {**cfg, "remotes": remotes}


def set_url(cfg: dict, name: str, url: str, allow_insecure_auth: bool = False) -> dict:
    """The opt-in belongs to the URL it was given for: a new URL without the flag drops it."""
    url = check_url(url)
    if name == ORIGIN:
        out = {**cfg, "remote_url": url}
        out.pop("allow_insecure_auth", None)
        return {**out, "allow_insecure_auth": True} if allow_insecure_auth else out
    get_remote(cfg, name)
    remotes = dict(cfg.get("remotes") or {})
    remotes[name] = {**remotes[name], "url": url}
    remotes[name].pop("allow_insecure_auth", None)
    if allow_insecure_auth:
        remotes[name]["allow_insecure_auth"] = True
    return {**cfg, "remotes": remotes}

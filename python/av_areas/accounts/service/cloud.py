"""Optional sync of a repository to the cloud, off by default."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import account_api, remotes, sync
from av_engine.callsite import repository
from av_engine.pending import load_pending_push, remove_pending_push
from av_engine.repo import load_config, save_config

from .. import contracts

REMOTE = "cloud"


def _entry(cfg: dict) -> dict:
    return (cfg.get("remotes") or {}).get(REMOTE) or {}


def _pending(repo_root) -> int:
    return len([e for e in load_pending_push(repo_root) if e.get("remote") == REMOTE])


def on(request: contracts.ForAccount, context) -> dict:
    repo_root = repository(context)
    name, entry, token = account_api.account_token(request.account, "cloud on")
    me = account_api.call(entry["url"], "GET", "/api/account/me", token=token, command="cloud on")
    if not me.get("email_verified"):
        raise AVError("validation", "Confirm your email address first (check your inbox).")
    cfg = load_config(repo_root)
    current = _entry(cfg)
    if current and current.get("url") != entry["url"]:
        raise AVError("validation", "A remote named 'cloud' already points elsewhere: `av remote remove cloud` first.")
    if not current:
        cfg = remotes.add_remote(cfg, REMOTE, entry["url"])
    cfg["remotes"][REMOTE].update(account=name, sync=True)
    save_config(repo_root, cfg)
    return {"account": name, "url": entry["url"]}


def off(request: contracts.Nothing, context) -> dict:
    repo_root = repository(context)
    cfg = load_config(repo_root)
    if _entry(cfg):
        cfg["remotes"][REMOTE]["sync"] = False
        save_config(repo_root, cfg)
    remove_pending_push(repo_root, {e["commit_hash"] for e in load_pending_push(repo_root)}, REMOTE)
    return {"sync": False}


def status(request: contracts.Nothing, context) -> dict:
    repo_root = repository(context)
    entry = _entry(load_config(repo_root))
    return {"sync": bool(entry.get("sync")), "url": entry.get("url"), "account": entry.get("account"),
            "pending": _pending(repo_root)}


def upload(request: contracts.Nothing, context) -> dict:
    repo_root = repository(context)
    if not _entry(load_config(repo_root)).get("sync"):
        raise AVError("validation", "Cloud sync is off: `av cloud on` first.")
    data = sync.push_queued(repo_root, remote=REMOTE)
    if data["reachable"] is False:
        raise AVError("unreachable_queued", "The cloud is not reachable; the commits stay queued.")
    return data

"""Named registries of a repository. `origin` is the repository's own `remote_url`; others live under `remotes`."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine import remotes
from av_engine.callsite import repository
from av_engine.pending import load_pending_push
from av_engine.repo import load_config, resolve_remote, save_config

from .. import contracts


def _apply(repo_root: Path, change) -> dict:
    cfg = load_config(repo_root)
    try:
        new_cfg = change(cfg)
    except remotes.RemoteConfigError as exc:
        raise AVError("validation", str(exc)) from None
    save_config(repo_root, new_cfg)
    if new_cfg.get("remote_url") and not cfg.get("remote_url"):
        from av_engine.sync import adopt_remote

        adopt_remote(repo_root)
    return new_cfg


def listing(request: contracts.Nothing, context) -> dict:
    cfg = load_config(repository(context))
    return {"remotes": [{"name": n, "url": r["url"], "default": n == remotes.ORIGIN}
                        for n, r in remotes.list_remotes(cfg).items()]}


def add(request: contracts.AddRemote, context) -> dict:
    cfg = _apply(repository(context), lambda c: remotes.add_remote(c, request.name, request.url))
    return {"added": request.name, "url": remotes.get_remote(cfg, request.name)["url"]}


def remove(request: contracts.OneName, context) -> dict:
    _apply(repository(context), lambda c: remotes.remove_remote(c, request.name))
    return {"removed": request.name}


def rename(request: contracts.RenameRemote, context) -> dict:
    _apply(repository(context), lambda c: remotes.rename_remote(c, request.old, request.new))
    return {"renamed": request.old, "to": request.new}


def set_url(request: contracts.SetRemoteUrl, context) -> dict:
    cfg = _apply(repository(context),
                 lambda c: remotes.set_url(c, request.name, request.url, request.allow_insecure_auth))
    return {"name": request.name, "url": remotes.get_remote(cfg, request.name)["url"]}


def show(request: contracts.OneName, context) -> dict:
    """The remote, whether its registry answers and how much waits for it."""
    from av_engine.client import VaultClient

    root = repository(context)
    cfg = load_config(root)
    try:
        info = remotes.get_remote(cfg, request.name)
    except remotes.RemoteConfigError as exc:
        raise AVError("validation", str(exc)) from None
    url, token = resolve_remote(root, cfg, remote=request.name)
    reachable = VaultClient(url, token).server_available()
    pending = [e for e in load_pending_push(root) if (e.get("remote") or "origin") == request.name]
    return {**info, "default": request.name == remotes.ORIGIN, "reachable": reachable, "pending_push": len(pending)}

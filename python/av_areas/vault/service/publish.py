"""Sending what is committed here and not yet on the registry, and the tags and metric names used here."""
from __future__ import annotations

from av_engine import sync
from av_engine.callsite import repository
from av_engine.pending import flush_pending_push
from av_engine.repo import load_config, load_registry

from .. import contracts


def list_meta(request: contracts.Nothing, context) -> dict:
    registry = load_registry(repository(context))
    return {"tags": sorted(registry["tags"]), "metrics": sorted(registry["metrics"])}


def _cloud_sync_on(repo_root) -> bool:
    cfg = load_config(repo_root)
    cloud = (cfg.get("remotes") or {}).get("cloud") or {}
    return bool(cloud.get("sync")) and cloud.get("url") != cfg.get("remote_url", "").rstrip("/")


def push(request: contracts.Push, context) -> dict:
    """Without a named registry, a configured cloud remote is pushed to as well."""
    root = repository(context)
    data = sync.push_queued(root, remote=request.remote, all_tags=request.all_tags, flush=flush_pending_push)
    if request.remote is None and _cloud_sync_on(root):
        data["cloud"] = sync.push_queued(root, remote="cloud", flush=flush_pending_push)
    return data

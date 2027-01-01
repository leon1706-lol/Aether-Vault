"""Causal links between a change and a result, and the search across runs. Both live on the registry."""
from __future__ import annotations

from av_engine import remote
from av_engine.repo import load_config

from .. import contracts
from .inputs import repository

_WHY = "the causal graph is server-authoritative."


def _registry(context) -> tuple:
    root = repository(context)
    return load_config(root), remote.require_online(root, _WHY)


def link(request: contracts.LinkCause, context) -> dict:
    cfg, client = _registry(context)
    return remote.call(client, "post", "/api/causal-links", failed="Registry rejected the causal link", json={
        "project_id": cfg["project_id"], "cause_type": request.cause_type, "cause_ref": request.cause_ref,
        "effect_metric": request.effect_metric, "effect_delta": request.effect_delta, "verified": request.verified,
    })


def show(request: contracts.ShowLinks, context) -> dict:
    cfg, client = _registry(context)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    if request.cause_ref:
        params["cause_ref"] = request.cause_ref
    return {"causal_links": (remote.look(client, "/api/causal-links", params=params) or {}).get("causal_links", [])}


def search_runs(request: contracts.SearchRuns, context) -> dict:
    cfg, client = _registry(context)
    answer = remote.call(client, "get", "/api/search/runs", failed="Search failed", params={
        "project_id": request.project_id or cfg.get("project_id"), "metric": request.metric,
        "direction": request.direction, "min_delta": request.min_delta,
    })
    return {"matches": answer.get("matches", [])}

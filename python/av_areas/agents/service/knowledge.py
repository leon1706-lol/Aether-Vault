"""What agents learned and disagree about: strategy entries, the versioned lessons document, claims on a shared board
and critiques that must be resolved before a promotion."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import online, repository

from .. import contracts
from .improver import now
from .shared import fetch, upload

_STRATEGY = "strategy memory is server-authoritative."
_LESSONS = "lessons are server-authoritative."
_BOARD = "the blackboard is server-authoritative."
_CRITIQUES = "reviews are server-authoritative."


def add_strategy(request: contracts.AddStrategy, context) -> dict:
    _, cfg, client = online(context, _STRATEGY)
    return remote.call(client, "post", "/api/strategy", failed="Registry rejected the strategy entry", json={
        "project_id": cfg["project_id"], "technique": request.technique, "outcome": request.outcome,
        "hyperparameters": request.hyperparameters, "data_mix": request.data_mix, "run_ids": list(request.run_ids)})


def search_strategy(request: contracts.SearchStrategy, context) -> dict:
    _, cfg, client = online(context, _STRATEGY)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    for name, value in (("technique", request.technique), ("outcome", request.outcome), ("q", request.query)):
        if value:
            params[name] = value
    return {"entries": (remote.look(client, "/api/strategy", params=params) or {}).get("entries", [])}


def show_strategy(request: contracts.OneStrategy, context) -> dict:
    """The table is small, so one entry is picked from the search instead of a route of its own."""
    rows = search_strategy(contracts.SearchStrategy(project_id=request.project_id), context)["entries"]
    match = next((row for row in rows if row["id"] == request.entry_id), None)
    if not match:
        raise AVError("validation", f"Unknown strategy entry: {request.entry_id}")
    return match


def update_lessons(request: contracts.UpdateLessons, context) -> dict:
    root, cfg, client = online(context, _LESSONS)
    document = dict(request.document)
    document.setdefault("updated_at", now())
    object_id = upload(root, client, document, "lessons")
    body = remote.call(client, "post", "/api/lessons", json={"project_id": cfg["project_id"], "object_id": object_id},
                       failed="Registry rejected the lessons update")
    return {**body, "object_id": object_id}


def current_lessons(request: contracts.CurrentLessons, context) -> dict | None:
    """The newest lessons document with its row, or None while nothing is published."""
    root, cfg, client = online(context, _LESSONS)
    resp = remote.send(client, "get", "/api/lessons/latest",
                       params={"project_id": request.project_id or cfg.get("project_id")})
    if resp.status_code != 200:
        return None
    row = resp.json()
    return {**row, "document": fetch(root, client, row["object_id"])}


def search_lessons(request: contracts.SearchLessons, context) -> dict:
    _, cfg, client = online(context, _LESSONS)
    params = {"project_id": request.project_id or cfg.get("project_id"), "q": request.query, "limit": request.limit}
    return {"lessons": (remote.look(client, "/api/lessons", params=params) or {}).get("lessons", [])}


def post_claim(request: contracts.PostClaim, context) -> dict:
    _, cfg, client = online(context, _BOARD)
    return remote.call(client, "post", "/api/blackboard", failed="Registry rejected the claim", json={
        "project_id": cfg["project_id"], "claim": request.claim, "evidence": list(request.evidence)})


def claims(request: contracts.ListClaims, context) -> dict:
    _, cfg, client = online(context, _BOARD)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    if request.status:
        params["status"] = request.status
    return {"entries": (remote.look(client, "/api/blackboard", params=params) or {}).get("entries", [])}


def resolve_claim(request: contracts.OneClaim, context) -> dict:
    _, _, client = online(context, _BOARD)
    return remote.call(client, "post", f"/api/blackboard/{request.entry_id}/resolve",
                       failed=f"Could not resolve {request.entry_id}")


def add_critique(request: contracts.AddCritique, context) -> dict:
    _, _, client = online(context, _CRITIQUES)
    return remote.call(client, "post", "/api/critiques", failed="Could not raise critique", json={
        "target_type": request.target_type, "target_id": request.target_id, "objection": request.objection})


def critiques(request: contracts.ListCritiques, context) -> dict:
    _, _, client = online(context, _CRITIQUES)
    params = {name: value for name, value in (("target_type", request.target_type), ("target_id", request.target_id),
                                              ("status", request.status)) if value}
    return {"critiques": (remote.look(client, "/api/critiques", params=params) or {}).get("critiques", [])}


def finish_critique(request: contracts.FinishCritique, context) -> dict:
    """Waiving, unlike resolving, means the objection stands and is overridden on purpose: it needs the `review` right."""
    repository(context)
    _, _, client = online(context, _CRITIQUES)
    action, critique_id = request.action, request.critique_id
    return remote.call(
        client, "post", f"/api/critiques/{critique_id}/{action}", json={"resolution": request.resolution},
        failed=f"Could not {action} critique",
        errors={403: ("scope_denied", f"Token lacks the 'review' scope required to {action} a critique."),
                409: ("validation", f"Critique {critique_id} is already finalized.")})

"""What the registry knows is going on: sandbox jobs of every machine, and the runs a scheduler can act on."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import repository
from av_engine.repo import load_config

from .. import contracts


def _ask(context, path: str, params: dict, offline: str) -> dict:
    root = repository(context)
    params = {"project_id": params.get("project_id") or load_config(root).get("project_id"),
              **{k: v for k, v in params.items() if k != "project_id" and v}}
    client = remote.registry(root)
    if not client.server_available():
        raise AVError("unreachable_queued", offline)
    return remote.look(client, path, params=params) or {}


def jobs(request: contracts.JobQueue, context) -> dict:
    found = _ask(context, "/api/sandbox/jobs", {"project_id": request.project_id, "state": request.state},
                 "Registry unreachable — the sandbox queue is server-authoritative.")
    return {"jobs": found.get("jobs", [])}


def runs(request: contracts.RunQueue, context) -> dict:
    found = _ask(context, "/api/scheduler/queue", {"project_id": request.project_id},
                 "Registry unreachable — cannot read the scheduler queue.")
    return {"queue": found.get("queue", [])}

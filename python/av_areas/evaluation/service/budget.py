"""Compute, storage and step limits of a run or a lineage. The registry counts the spend."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import online

from .. import contracts

_WHY = "budgets are server-authoritative."


def set_budget(request: contracts.SetBudget, context) -> dict:
    limits = (request.compute_seconds_limit, request.storage_bytes_limit, request.step_limit)
    if all(limit is None for limit in limits):
        raise AVError("validation", "Provide at least one of --compute-seconds/--storage-bytes/--steps.")
    _, cfg, client = online(context, _WHY)
    return remote.call(client, "post", "/api/budgets", failed="Registry rejected the budget", json={
        "project_id": cfg["project_id"], "scope": request.scope, "scope_ref": request.scope_ref,
        "compute_seconds_limit": request.compute_seconds_limit,
        "storage_bytes_limit": request.storage_bytes_limit, "step_limit": request.step_limit,
    })


def show(request: contracts.OneBudget, context) -> dict:
    _, _, client = online(context, _WHY)
    return remote.call(client, "get", f"/api/budgets/{request.budget_id}", failed=f"Unknown budget: {request.budget_id}")


def attach(request: contracts.AttachBudget, context) -> dict:
    _, _, client = online(context, _WHY)
    return remote.call(client, "post", f"/api/runs/{request.run_id}/budget", json={"budget_id": request.budget_id},
                       failed="Could not attach budget")


def consume(request: contracts.SpendBudget, context) -> dict:
    """The spend is recorded first in any case; over a limit, the refusal `budget_exhausted` carries the budget."""
    _, _, client = online(context, _WHY)
    body = remote.call(client, "post", f"/api/budgets/{request.budget_id}/consume", failed="Could not record spend",
                       json={"compute_seconds": request.compute_seconds, "storage_bytes": request.storage_bytes,
                             "steps": request.steps, **({"auto_stop": True} if request.auto_stop else {})})
    if body["exhausted"]:
        stopped = f" Stopped runs: {', '.join(body['stopped_runs'])}." if body.get("stopped_runs") else ""
        raise AVError("budget_exhausted",
                      f"Budget {request.budget_id} exhausted on: {', '.join(body['exceeded_dims'])} "
                      "(the spend above was still recorded)." + stopped, body)
    return body

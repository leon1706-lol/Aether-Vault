"""Curriculum tasks and experiment plans. A plan is an object in the vault: hypotheses, ablations, budget and stop
rules, attached to a run before or after it starts."""
from __future__ import annotations

import json
from pathlib import Path

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import online, repository

from .. import contracts, rules
from .shared import fetch, upload

_TASKS = "tasks are server-authoritative."
_PLANS = "plans are server-authoritative."


def propose_task(request: contracts.ProposeTask, context) -> dict:
    _, cfg, client = online(context, _TASKS)
    return remote.call(client, "post", "/api/tasks", failed="Registry rejected the task", json={
        "project_id": cfg["project_id"], "title": request.title, "description": request.description,
        "difficulty": request.difficulty})


def tasks(request: contracts.ListTasks, context) -> dict:
    _, cfg, client = online(context, _TASKS)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    if request.status:
        params["status"] = request.status
    return {"tasks": (remote.look(client, "/api/tasks", params=params) or {}).get("tasks", [])}


def set_task_status(request: contracts.SetTaskStatus, context) -> dict:
    _, _, client = online(context, _TASKS)
    return remote.call(client, "post", f"/api/tasks/{request.task_id}/status", json={"status": request.status},
                       failed=f"Could not set task {request.task_id} to {request.status!r}")


def read_plan(file: str) -> dict:
    try:
        return json.loads(Path(file).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AVError("validation", f"{file} is not valid JSON: {exc}") from None


def check_plan(request: contracts.PlanFile, context) -> dict:
    """A look at the file only, without the registry."""
    repository(context)
    problems = rules.plan_problems(read_plan(request.file))
    return {"valid": not problems, "problems": problems}


def create_plan(request: contracts.CreatePlan, context) -> dict:
    root, cfg, client = online(context, _PLANS)
    object_id = upload(root, client, request.document, "plan")
    body = remote.call(client, "post", "/api/plans", json={"project_id": cfg["project_id"], "object_id": object_id},
                       failed="Registry rejected the plan")
    return {**body, "object_id": object_id}


def show_plan(request: contracts.OnePlan, context) -> dict:
    root, _, client = online(context, _PLANS)
    row = remote.call(client, "get", f"/api/plans/{request.plan_id}", failed=f"Unknown plan: {request.plan_id}")
    return {**row, "document": fetch(root, client, row["object_id"])}


def attach_plan(request: contracts.AttachPlan, context) -> dict:
    _, _, client = online(context, _PLANS)
    return remote.call(client, "post", f"/api/runs/{request.run_id}/plan", json={"plan_id": request.plan_id},
                       failed="Could not attach plan")

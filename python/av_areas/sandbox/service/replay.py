"""Replaying an agent's recorded decisions, and running their commands again when a trusted key signed the log."""
from __future__ import annotations

import re

from av_core.errors import AVError
from av_core.jobs import JobSpec
from av_engine import casobj, remote
from av_engine.callsite import repository

from .. import contracts
from . import replay_policy
from .jobs import driver_for


def _find_log(client, target: str) -> dict:
    """`target` is an action-log id or a run id."""
    resp = remote.send(client, "get", f"/api/action-logs/{target}")
    if resp.status_code == 200:
        return resp.json()
    resp = remote.send(client, "get", "/api/action-logs", params={"run_id": target})
    rows = resp.json().get("action_logs", []) if resp.status_code == 200 else []
    if not rows:
        raise AVError("validation", f"Unknown action log or run: {target}")
    return rows[0]


def replay(request: contracts.ReplayActions, context) -> dict:
    root = repository(context)
    client = remote.registry(root)
    if not client.server_available():
        raise AVError("unreachable_queued", "Registry unreachable — cannot fetch the action log.")
    row = _find_log(client, request.target)
    document = casobj.read_object(root, row["object_id"])
    if document is None and client.download_object(row["object_id"], casobj.object_path(root, row["object_id"])):
        document = casobj.read_object(root, row["object_id"])
    actions = (document or {}).get("actions", [])
    results = _execute(request, context, root, row, document, actions) if request.execute else []
    return {"log_id": row["id"], "actions": actions, "executed": results}


def _execute(request, context, root, row: dict, document, actions: list) -> list[dict]:
    """Every command is checked before the first one runs, and the person confirms the list (`extra["confirm"]`)."""
    if request.driver is None:
        raise AVError("validation", "--execute needs --driver docker|kubernetes|slurm: replayed commands never run "
                                    "on the local driver.")
    why = replay_policy.log_signer_problem(document, root)
    if why:
        raise AVError("policy_denied", f"Refusing to execute: {why}.")
    todo = [(i, action) for i, action in enumerate(actions) if action.get("command")]
    for i, action in todo:
        why = replay_policy.command_problem(action["command"])
        if why:
            raise AVError("policy_denied", f"Refusing to execute action #{i}: {why}.")
    confirm = context.extra.get("confirm")
    if confirm is None:
        raise AVError("validation", "Running replayed commands needs a confirmation.")
    if todo:
        confirm(todo)
    driver = driver_for(request.driver, root)
    results = []
    for i, action in todo:
        job_id = f"replay-{re.sub(r'[^A-Za-z0-9]', '', str(row['id']))[:8]}-{i}"
        status = driver.submit(JobSpec(job_id=job_id, command=action["command"], cwd=root))
        results.append({"index": i, "action": action["action"], "state": status.state,
                        "exit_code": status.exit_code})
    return results

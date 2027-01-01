"""Evaluation suites and their results. The registry holds them: a score needs the `scorer` right there."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from av_core.errors import AVError
from av_engine import casobj, remote
from av_engine.callsite import online

from .. import contracts

_WHY = "the eval registry is server-authoritative."


def _look(client, path: str, params: dict, key: str) -> list:
    return (remote.look(client, path, params=params) or {}).get(key, [])


def register(request: contracts.RegisterSuite, context) -> dict:
    root, cfg, client = online(context, _WHY)
    try:
        suite = json.loads(Path(request.file).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AVError("validation", f"{request.file} is not valid JSON: {exc}") from None
    object_id = casobj.write_object(root, suite)
    if not client.upload_object(casobj.object_path(root, object_id), object_id):
        raise AVError("unreachable_queued", "Failed to upload the eval suite object.")
    body = remote.call(client, "post", "/api/eval/suites", failed="Registry rejected the eval suite", json={
        "project_id": cfg["project_id"], "object_id": object_id, "name": request.name, "blind": request.blind,
    })
    return {**body, "object_id": object_id, "blind": request.blind}


def listing(request: contracts.InProject, context) -> dict:
    _, cfg, client = online(context, _WHY)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    return {"suites": _look(client, "/api/eval/suites", params, "suites")}


def show(request: contracts.OneSuite, context) -> dict:
    _, _, client = online(context, _WHY)
    return remote.call(client, "get", f"/api/eval/suites/{request.suite_id}",
                       failed=f"Unknown eval suite: {request.suite_id}")


def freeze(request: contracts.OneSuite, context) -> dict:
    _, _, client = online(context, _WHY)
    return remote.call(client, "post", f"/api/eval/suites/{request.suite_id}/freeze",
                       failed=f"Could not freeze {request.suite_id}",
                       errors={403: ("scope_denied", "Token lacks the 'eval:write' scope required to freeze a suite.")})


def score(request: contracts.ScoreSuite, context) -> dict:
    _, cfg, client = online(context, _WHY)
    return remote.call(client, "post", "/api/eval/results", failed="Registry rejected the score",
                       errors={403: ("scope_denied", "Token lacks the 'scorer' scope required to record a score.")},
                       json={"project_id": cfg["project_id"], "suite_id": request.suite_id, "run_id": request.run_id,
                             "score": request.score or {}})


def results(request: contracts.ListResults, context) -> dict:
    _, cfg, client = online(context, _WHY)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    if request.suite_id:
        params["suite_id"] = request.suite_id
    if request.run_id:
        params["run_id"] = request.run_id
    return {"eval_results": _look(client, "/api/eval/results", params, "eval_results")}


def reveal(request: contracts.OneResult, context) -> dict:
    _, _, client = online(context, _WHY)
    return remote.call(client, "post", f"/api/eval/results/{request.result_id}/reveal",
                       failed=f"Could not reveal result {request.result_id}",
                       errors={403: ("scope_denied", "Token lacks the 'scorer' scope required to reveal a result.")})


def add_adapter(request: contracts.AddAdapter, context) -> dict:
    _, cfg, client = online(context, _WHY)
    return remote.call(client, "post", "/api/eval/adapters", failed="Registry rejected the adapter", json={
        "project_id": cfg["project_id"], "name": request.name, "command": request.command,
    })


def adapters(request: contracts.InProject, context) -> dict:
    _, cfg, client = online(context, _WHY)
    params = {"project_id": request.project_id or cfg.get("project_id")}
    return {"adapters": _look(client, "/api/eval/adapters", params, "adapters")}


def run_adapter(request: contracts.RunAdapter, context) -> dict:
    """JSON on stdin, JSON on stdout; another exit code is a failed scoring. The command is the registry's, not
    whatever is checked in."""
    rows = adapters(contracts.InProject(request.project_id), context)["adapters"]
    name = request.name
    adapter = next((r for r in rows if r["name"] == name), None)
    if not adapter:
        raise AVError("validation", f"Unknown adapter: {name}")
    payload = Path(request.input_file).read_text(encoding="utf-8") if request.input_file else "{}"
    try:
        # the registered adapter's own argument list, no shell; `request` is the typed request, not a web request
        proc = subprocess.run(adapter["command"], input=payload, capture_output=True, text=True, timeout=300)  # nosemgrep: python.django.security.injection.command.subprocess-injection.subprocess-injection
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AVError("validation", f"Adapter '{name}' failed to run: {exc}") from None
    if proc.returncode != 0:
        raise AVError("validation", f"Adapter '{name}' exited {proc.returncode} (failed scoring): {proc.stderr[:300]}")
    try:
        return {"name": name, "result": json.loads(proc.stdout)}
    except json.JSONDecodeError:
        raise AVError("validation", f"Adapter '{name}' did not print valid JSON on stdout.") from None

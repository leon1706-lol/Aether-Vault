"""Many migrations run for an organisation: connections, batches, jobs, approval and rights, kept by the registry and
carried out by a worker."""
from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from urllib.parse import quote

from av_core.errors import AVError
from av_engine import accounts_store, remote
from av_engine.callsite import repository
from av_integrations.migration import discover, worker
from av_plugin_sdk.errors import PluginError

from .. import contracts


def _call(context, what: str, method: str, path: str, missing: str = "Not found.", **request):
    return remote.administer(remote.registry(repository(context)), method, path, what=f"migrate org {what}",
                             missing=missing, **request)


def _job(context, what: str, job_id: str, tail: str = "", method: str = "GET", **request):
    return _call(context, what, method, f"/api/migration/jobs/{job_id}{tail}", missing="No such job.", **request)


def _window(window: str | None) -> dict:
    if not window:
        return {}
    start, dash, end = window.partition("-")
    if not dash:
        raise AVError("validation", "--window is written HH:MM-HH:MM (UTC)")
    return {"window_start": start, "window_end": end}


def _json_file(path: str | None) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise AVError("validation", f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise AVError("validation", f"{path} must hold a JSON object")
    return data


def share_connection(request: contracts.ShareConnection, context) -> dict:
    try:
        record = accounts_store.connection(request.name)
        secret = accounts_store.connection_secret(request.name)
    except accounts_store.AccountError as exc:
        raise AVError("validation", str(exc)) from exc
    options = {**record.get("options", {}), **{key: value for key, value in request.limits.items() if value}}
    body = {"name": request.name, "kind": record["kind"], "url": record.get("url", ""), "options": options}
    if secret:
        body["secret"] = secret
    return _call(context, "connection share", "POST", "/api/migration/connections", json=body)


def connections(request: contracts.Nothing, context) -> dict:
    return {"connections": _call(context, "connection list", "GET", "/api/migration/connections")}


def remove_connection(request: contracts.OneName, context) -> dict:
    return _call(context, "connection remove", "DELETE", f"/api/migration/connections/{request.name}",
                 missing="No such connection.")


def find(request: contracts.DiscoverOrg, context) -> dict:
    try:
        target = discover.Target()
        if request.connection:
            name = request.connection
            record = accounts_store.connection(name)
            target = discover.Target(record.get("url", ""),
                                     lambda host: accounts_store.connection_secret(name, host=host),
                                     bool(record.get("allow_private")))
        rows = discover.discover(request.address, target)
    except accounts_store.AccountError as exc:
        raise AVError("validation", str(exc)) from exc
    except PluginError as exc:
        raise AVError("validation", f"{exc.message} {exc.next_step}".strip()) from exc
    return {"found": rows, "bytes": sum(r["bytes"] or 0 for r in rows)}


def create_batch(request: contracts.CreateBatch, context) -> dict:
    body = {"name": request.name, **_window(request.window)}
    if request.parallel:
        body["max_parallel"] = request.parallel
    return _call(context, "batch create", "POST", "/api/migration/batches", json=body)


def batches(request: contracts.Nothing, context) -> dict:
    return {"batches": _call(context, "batch list", "GET", "/api/migration/batches")}


def batch(request: contracts.OneBatch, context) -> dict:
    found = next((b for b in _call(context, "batch show", "GET", "/api/migration/batches")
                  if b["id"] == request.batch_id), None)
    if found is None:
        raise AVError("validation", "No such batch.")
    jobs = _call(context, "batch show", "GET", f"/api/migration/jobs?batch={quote(request.batch_id)}")
    return {**found, "jobs": jobs}


def schedule(request: contracts.ScheduleBatch, context) -> dict:
    body = _window(request.window)
    if request.parallel:
        body["max_parallel"] = request.parallel
    return _call(context, "schedule", "POST", f"/api/migration/batches/{request.batch_id}/schedule",
                 missing="No such batch.", json=body)


def add_job(request: contracts.AddJob, context) -> dict:
    body = {"batch": request.batch_id, "source": request.source, "target_project": request.target,
            "plan": _json_file(request.plan_file)}
    if request.connection:
        body["connection"] = request.connection
    if request.repeat:
        body["repeat_minutes"] = request.repeat
    return _call(context, "job add", "POST", "/api/migration/jobs", missing="No such batch.", json=body)


def jobs(request: contracts.ListJobs, context) -> dict:
    params = {k: v for k, v in (("batch", request.batch_id), ("state", request.state)) if v}
    return {"jobs": _call(context, "job list", "GET", "/api/migration/jobs", params=params or None)}


def job(request: contracts.OneJob, context) -> dict:
    return _job(context, "job show", request.job_id)


def job_report(request: contracts.OneJob, context) -> dict:
    data = _job(context, "report", request.job_id)
    return {"job": request.job_id, "state": data["state"], "report": data["report"]}


def job_to_approve(request: contracts.OneJob, context) -> dict:
    return _job(context, "approve", request.job_id)


def approve(request: contracts.ApproveJob, context) -> dict:
    return _job(context, "approve", request.job_id, "/approve", "POST", json={"plan_hash": request.plan_hash})


def move(request: contracts.MoveJob, context) -> dict:
    """`reject`, `retry` or `cancel` a job."""
    return _job(context, request.to, request.job_id, f"/{request.to}", "POST")


def assign(request: contracts.AssignJob, context) -> dict:
    return _job(context, "assign", request.job_id, "/change", "POST", json={"owner": request.owner})


def summary(request: contracts.Summary, context) -> dict:
    return _call(context, "summary", "GET", f"/api/migration/summary?batch={quote(request.batch_id)}")


def certificates(request: contracts.Nothing, context) -> dict:
    return {"certificates": _call(context, "certificates", "GET", "/api/migration/certificates")}


def certificate(request: contracts.OrgCertificate, context) -> dict:
    """One certificate by the start of its id, written to `request.target` when given."""
    wanted = request.certificate_id
    found = next((r["id"] for r in _call(context, "certificates", "GET", "/api/migration/certificates")
                  if r["id"].startswith(wanted)), wanted)
    data = _call(context, "certificates", "GET", f"/api/migration/certificates/{found}",
                 missing="No such certificate.")
    if request.target:
        target = Path(request.target)
        if target.exists():
            raise AVError("validation", f"{target} already exists.")
        target.write_text(json.dumps(data["certificate"], indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return data


def dry_run(request: contracts.Nothing, context) -> dict:
    return _call(context, "dry-run", "GET", "/api/migration/dry-run")


def map_user(request: contracts.MapUser, context) -> dict:
    return _call(context, "users map", "POST", "/api/migration/identities", json={
        "source": request.source, "foreign_user": request.foreign_user, "username": request.username})


def users(request: contracts.Nothing, context) -> dict:
    return {"users": _call(context, "users list", "GET", "/api/migration/identities")}


def permissions(request: contracts.OneJob, context) -> dict:
    return _job(context, "permissions show", request.job_id, "/permissions")


def apply_permissions(request: contracts.ApplyPermissions, context) -> dict:
    """`context.extra["confirm"]()`, when given, ends the call to refuse."""
    confirm = context.extra.get("confirm")
    if confirm:
        confirm()
    return _job(context, "permissions apply", request.job_id, "/permissions/apply", "POST",
                json={"only": request.only} if request.only else {})


def work(request: contracts.RunWorker, context) -> dict:
    """Takes the registry's jobs and runs them here. `context.extra["say"](line)` hears what happens."""
    from av_engine.client import VaultClient

    if not request.token:
        raise AVError("auth_failed", "set AV_API_TOKEN to a token with the migration:write scope")
    name = re.sub(r"[^A-Za-z0-9._-]", "-", request.name or socket.gethostname())[:64] or "worker"
    folder = Path(request.work) if request.work else Path.home() / ".aether-vault" / "migration-work"
    try:
        done = worker.run(VaultClient(request.server, request.token), folder.resolve(), name, once=request.once,
                          say=context.extra.get("say") or (lambda line: None), region=request.region, isolate=True)
    except KeyboardInterrupt:
        done = 0
    except Exception as error:
        refused = worker.refusal(error)
        if refused is None:
            raise
        raise AVError(*refused) from error
    return {"worker": name, "jobs": done}

"""av migrate org — many migrations run for an organisation (AV Main): connections, batches, jobs, approval, rights."""
import json as _json
import os
from pathlib import Path
from urllib.parse import quote

import click

from . import admin_http
from .core import current_output_mode, ensure_repo, fail
from . import output


def _call(command: str, method: str, path: str, missing: str = "Not found.", **request):
    return admin_http.call(ensure_repo(), f"migrate org {command}", method, path, missing=missing, **request)


def _json_file(command: str, path: str | None) -> dict:
    if not path:
        return {}
    try:
        data = _json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        fail(None, "validation", f"cannot read {path}: {exc}", command=f"migrate org {command}")
    if not isinstance(data, dict):
        fail(None, "validation", f"{path} must hold a JSON object", command=f"migrate org {command}")
    return data


def _window(command: str, window: str | None) -> dict:
    if not window:
        return {}
    start, dash, end = window.partition("-")
    if not dash:
        fail(None, "validation", "--window is written HH:MM-HH:MM (UTC)", command=f"migrate org {command}")
    return {"window_start": start, "window_end": end}


def _job_line(job: dict) -> str:
    return f"{job['id']}  {job['state']:<18} {job['target_project']:<20} {job['source']}  ({job['owner']})"


@click.group()
def org() -> None:
    """Organisation-wide migration on the registry."""


@org.group()
def connection() -> None:
    """Sign-ins a worker may use."""


@connection.command("share")
@click.argument("name")
@click.option("--parallel", type=click.IntRange(1, 64), help="Jobs that may use it at once (default: no limit).")
@click.option("--workers", type=click.IntRange(1, 32), help="Files copied at once by a job (default 4).")
@click.option("--limit-rate", "rate", type=click.IntRange(1), help="Bytes a second for one job (default: no limit).")
@click.option("--requests-per-second", "per_second", type=click.IntRange(1, 10000), help="Requests to the source.")
def connection_share(name: str, parallel: int | None, workers: int | None, rate: int | None,
                     per_second: int | None) -> None:
    """Copy one of your `av connection` entries, with its secret, to the registry."""
    from av_engine import accounts_store

    try:
        record = accounts_store.connection(name)
        secret = accounts_store.connection_secret(name)
    except accounts_store.AccountError as exc:
        fail(None, "validation", str(exc), command="migrate org connection share")
    limits = {"max_parallel": parallel, "workers": workers, "max_rate": rate, "requests_per_second": per_second}
    options = {**record.get("options", {}), **{key: value for key, value in limits.items() if value}}
    body = {"name": name, "kind": record["kind"], "url": record.get("url", ""), "options": options}
    if secret:
        body["secret"] = secret
    data = _call("connection share", "POST", "/api/migration/connections", json_body=body)
    output.finish("migrate org connection share", data, f"Shared '{name}'. Only a worker that holds a job gets its secret.")


@connection.command("list")
def connection_list() -> None:
    """The registry's connections, without secrets."""
    rows = _call("connection list", "GET", "/api/migration/connections")
    output.finish("migrate org connection list", {"connections": rows}, "\n".join(f"{r['name']:<20} {r['kind']:<12} {r['url']}" for r in rows) or "No shared connections.")


@connection.command("remove")
@click.argument("name")
def connection_remove(name: str) -> None:
    """Delete a shared connection."""
    data = _call("connection remove", "DELETE", f"/api/migration/connections/{name}", missing="No such connection.")
    output.finish("migrate org connection remove", data, f"Removed '{name}'.")


@org.command("discover")
@click.argument("address")
@click.option("--connection", "connection_name", help="One of your `av connection` entries.")
def discover_command(address: str, connection_name: str | None) -> None:
    """List what an organisation holds: github:ORG, gitlab:GROUP, huggingface:AUTHOR, wandb:ENTITY, clearml:,
    mlflow+https://SERVER or a bucket. Nothing is changed."""
    from av_engine import accounts_store
    from av_integrations.migration import discover
    from av_plugin_sdk.errors import PluginError

    try:
        target = discover.Target()
        if connection_name:
            record = accounts_store.connection(connection_name)
            target = discover.Target(record.get("url", ""),
                                     lambda host: accounts_store.connection_secret(connection_name, host=host),
                                     bool(record.get("allow_private")))
        rows = discover.discover(address, target)
    except accounts_store.AccountError as exc:
        fail(None, "validation", str(exc), command="migrate org discover")
    except PluginError as exc:
        fail(None, "validation", f"{exc.message} {exc.next_step}".strip(), command="migrate org discover")
    total = sum(r["bytes"] or 0 for r in rows)
    lines = [f"{r['kind']:<10} {r['name']:<40} {r['source']}" for r in rows]
    lines.append(f"{len(rows)} found" + (f", {total / 1e9:.2f} GB where the size is known." if total else "."))
    output.finish("migrate org discover", {"found": rows, "bytes": total}, "\n".join(lines))


@org.group()
def batch() -> None:
    """Groups of jobs with a time window."""


@batch.command("create")
@click.argument("name")
@click.option("--window", help="Run only between these times, HH:MM-HH:MM in UTC.")
@click.option("--parallel", type=click.IntRange(1, 64), help="Jobs of this batch at once (default 2).")
def batch_create(name: str, window: str | None, parallel: int | None) -> None:
    """Make a batch."""
    body = {"name": name, **_window("batch create", window)}
    if parallel:
        body["max_parallel"] = parallel
    data = _call("batch create", "POST", "/api/migration/batches", json_body=body)
    output.finish("migrate org batch create", data, f"Batch {data['id']}.")


@batch.command("list")
def batch_list() -> None:
    """Every batch with its job counts."""
    rows = _call("batch list", "GET", "/api/migration/batches")
    lines = [f"{r['id']}  {r['name']:<20} {r['window_start'] or 'any'}-{r['window_end'] or 'time'}  "
             + ", ".join(f"{n} {state}" for state, n in r["jobs"].items()) for r in rows]
    output.finish("migrate org batch list", {"batches": rows}, "\n".join(lines) or "No batches.")


@batch.command("show")
@click.argument("batch_id")
def batch_show(batch_id: str) -> None:
    """One batch: its window, limit and jobs."""
    found = next((b for b in _call("batch show", "GET", "/api/migration/batches") if b["id"] == batch_id), None)
    if found is None:
        fail(None, "validation", "No such batch.", command="migrate org batch show")
    jobs = _call("batch show", "GET", f"/api/migration/jobs?batch={quote(batch_id)}")
    lines = [f"{found['name']}: {found['window_start'] or 'any'}-{found['window_end'] or 'time'}, "
             f"{found['max_parallel']} at once", *(_job_line(j) for j in jobs)]
    output.finish("migrate org batch show", {**found, "jobs": jobs}, "\n".join(lines))


@org.command("schedule")
@click.argument("batch_id")
@click.option("--window", help="HH:MM-HH:MM in UTC; without it the batch may run at any time.")
@click.option("--parallel", type=click.IntRange(1, 64))
def schedule(batch_id: str, window: str | None, parallel: int | None) -> None:
    """Change when a batch runs."""
    body = _window("schedule", window)
    if parallel:
        body["max_parallel"] = parallel
    data = _call("schedule", "POST", f"/api/migration/batches/{batch_id}/schedule", missing="No such batch.",
                 json_body=body)
    output.finish("migrate org schedule", data, f"Batch {batch_id}: {window or 'any time'}.")


@org.group()
def job() -> None:
    """One source moved into one project."""


@job.command("add")
@click.option("--batch", "batch_id", required=True)
@click.option("--source", required=True, help="Address of what is moved.")
@click.option("--target", required=True, help="Project id it goes to.")
@click.option("--connection", "connection_name", help="A shared connection.")
@click.option("--plan", "plan_file", type=click.Path(exists=True, dir_okay=False), help="The migration plan (JSON).")
@click.option("--repeat", type=click.IntRange(5, 10080), help="Run again every N minutes (continuous sync).")
def job_add(batch_id, source, target, connection_name, plan_file, repeat) -> None:
    """Add a job; it waits for approval."""
    body = {"batch": batch_id, "source": source, "target_project": target, "plan": _json_file("job add", plan_file)}
    if connection_name:
        body["connection"] = connection_name
    if repeat:
        body["repeat_minutes"] = repeat
    data = _call("job add", "POST", "/api/migration/jobs", missing="No such batch.", json_body=body)
    output.finish("migrate org job add", data, f"{data['id']} waits for approval (plan {data['plan_hash'][:12]}).")


@job.command("list")
@click.option("--batch", "batch_id")
@click.option("--state")
def job_list(batch_id: str | None, state: str | None) -> None:
    """Jobs, oldest first."""
    params = {k: v for k, v in (("batch", batch_id), ("state", state)) if v}
    rows = _call("job list", "GET", "/api/migration/jobs", params=params or None)
    output.finish("migrate org job list", {"jobs": rows}, "\n".join(map(_job_line, rows)) or "No jobs.")


@job.command("show")
@click.argument("job_id")
def job_show(job_id: str) -> None:
    """One job with its history."""
    data = _call("job show", "GET", f"/api/migration/jobs/{job_id}", missing="No such job.")
    lines = [_job_line(data), f"plan {data['plan_hash']}: " + _json.dumps(data["plan"], sort_keys=True)]
    lines += [f"  {e['ts'][:19]} {e['kind']:<14} {e['who']}" for e in data["events"]]
    output.finish("migrate org job show", data, "\n".join(lines))


@org.command("approve")
@click.argument("job_id")
@click.option("--plan-hash", help="Approve only if the plan is still this one.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def approve(job_id: str, plan_hash: str | None, yes: bool) -> None:
    """Approve a job's plan."""
    found = _call("approve", "GET", f"/api/migration/jobs/{job_id}", missing="No such job.")
    if not (yes or plan_hash):
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --plan-hash or --yes to approve.", command="migrate org approve")
        click.echo(_job_line(found))
        click.echo(_json.dumps(found["plan"], indent=2, sort_keys=True))
        click.confirm("Approve this plan?", abort=True)
    data = _call("approve", "POST", f"/api/migration/jobs/{job_id}/approve", missing="No such job.",
                 json_body={"plan_hash": plan_hash or found["plan_hash"]})
    output.finish("migrate org approve", data, f"{job_id} approved.")


def _move(command: str, help_text: str):
    def run(job_id: str) -> None:
        data = _call(command, "POST", f"/api/migration/jobs/{job_id}/{command}", missing="No such job.")
        output.finish(f"migrate org {command}", data, f"{job_id}: {data['state']}.")

    run.__doc__ = help_text
    org.command(command)(click.argument("job_id")(run))


_move("reject", "Refuse a job that waits for approval.")
_move("retry", "Run a failed job again.")
_move("cancel", "Stop a job for good.")


@org.command("assign")
@click.argument("job_id")
@click.argument("owner")
def assign(job_id: str, owner: str) -> None:
    """Give a job to OWNER."""
    data = _call("assign", "POST", f"/api/migration/jobs/{job_id}/change", missing="No such job.",
                 json_body={"owner": owner})
    output.finish("migrate org assign", data, f"{job_id} belongs to {data['owner']}.")


@org.command("report")
@click.argument("job_id")
def report(job_id: str) -> None:
    """What a job's last run reported."""
    data = _call("report", "GET", f"/api/migration/jobs/{job_id}", missing="No such job.")
    output.finish("migrate org report", {"job": job_id, "state": data["state"], "report": data["report"]}, _json.dumps(data["report"], indent=2, sort_keys=True) if data["report"] else f"{job_id}: no report yet.")


@org.command("summary")
@click.option("--batch", "batch_id", default="", help="Only this batch.")
def summary(batch_id: str) -> None:
    """Progress, data moved and reused, verification, failures and what still depends on the old system."""
    data = _call("summary", "GET", f"/api/migration/summary?batch={quote(batch_id)}")
    states = ", ".join(f"{n} {state}" for state, n in sorted(data["states"].items())) or "no jobs"
    lines = [f"Jobs: {data['jobs']} ({states})",
             f"Moved: {data['bytes']} bytes, {data['commits']} commits",
             f"Verified: {data['verified']} of {data['transferred']} files; failed {data['failed']}, "
             f"unsupported {data['unsupported']}, open {data['open']}",
             f"Saved by storing once: {data['estimated_savings_bytes']} bytes "
             f"({data['duplicate_files_across_jobs']} files are in more than one job)",
             f"Still in the old system: {data['remaining_external']} referenced files"]
    if data["unsupported_metadata"]:
        lines.append(f"Not carried over: {', '.join(data['unsupported_metadata'])}")
    output.finish("migrate org summary", data, "\n".join(lines))


@org.command("certificates")
@click.argument("certificate_id", required=False)
@click.option("-o", "--output", "target", type=click.Path(dir_okay=False, path_type=Path),
              help="Write that certificate to a file, to check it with `av migrate certificate verify`.")
def certificates(certificate_id: str | None, target: Path | None) -> None:
    """The certificates of this organisation's migrations, or one of them."""
    if not certificate_id:
        rows = _call("certificates", "GET", "/api/migration/certificates")
        output.finish("migrate org certificates", {"certificates": rows}, "\n".join(f"{r['id'][:12]}  {r['result']:<24} {r['project']:<20} {r['job']}" for r in rows)
              or "No certificates.")
        return
    found = next((r["id"] for r in _call("certificates", "GET", "/api/migration/certificates")
                  if r["id"].startswith(certificate_id)), certificate_id)
    data = _call("certificates", "GET", f"/api/migration/certificates/{found}", missing="No such certificate.")
    if target:
        if target.exists():
            fail(None, "validation", f"{target} already exists.", command="migrate org certificates")
        target.write_text(_json.dumps(data["certificate"], indent=1, sort_keys=True) + "\n", encoding="utf-8")
    output.finish("migrate org certificates", data, f"{data['result']}: signed by {data['signer']}"
          + (f"; written to {target}" if target else ""))


@org.command("dry-run")
def dry_run() -> None:
    """Every open job in the order it would run, with size, time, users, region and what the rules say. Read only."""
    data = _call("dry-run", "GET", "/api/migration/dry-run")
    lines = []
    for row in data["jobs"]:
        size, seconds = ("?" if row[key] is None else row[key] for key in ("bytes", "seconds"))
        lines.append(f"{row['order']:>3}. {row['id']}  {row['target_project']:<20} {size:>14} bytes  {seconds:>7} s  "
                     f"{row['owner']}")
        lines.append(f"     users {len(row['users'])}, region {row['region'] or 'unknown'}, secrets: {row['secrets']}")
        if row["stays_behind"]:
            lines.append(f"     stays behind: {', '.join(str(x) for x in row['stays_behind'])}")
        lines += [f"    refused: {reason}" for reason in row["refusals"]]
    lines.append(f"{len(data['jobs'])} jobs, {data['bytes']} bytes known, {data['size_unknown']} of unknown size, "
                 f"at most {data['seconds']} s where estimated, {data['users']} users, {data['refused']} refused.")
    output.finish("migrate org dry-run", data, "\n".join(lines))


@org.group()
def users() -> None:
    """Which AV user a user of the old system is."""


@users.command("map")
@click.argument("source")
@click.argument("foreign_user")
@click.argument("username")
def users_map(source: str, foreign_user: str, username: str) -> None:
    """SOURCE's user FOREIGN_USER is the AV user USERNAME."""
    data = _call("users map", "POST", "/api/migration/identities",
                 json_body={"source": source, "foreign_user": foreign_user, "username": username})
    output.finish("migrate org users map", data, f"{source}:{foreign_user} is {username}.")


@users.command("list")
def users_list() -> None:
    """The confirmed matches."""
    rows = _call("users list", "GET", "/api/migration/identities")
    output.finish("migrate org users list", {"users": rows}, "\n".join(
        f"{r['source']}:{r['foreign_user']} -> {r['username']}  (by {r['confirmed_by']})" for r in rows)
        or "No users are matched.")


@org.group()
def permissions() -> None:
    """Old access rights turned into suggested AV roles."""


@permissions.command("show")
@click.argument("job_id")
def permissions_show(job_id: str) -> None:
    """The suggested role per user. Nothing is granted."""
    data = _call("permissions show", "GET", f"/api/migration/jobs/{job_id}/permissions", missing="No such job.")
    lines = [f"Project {data['target_project']}, owner {data['owner']}"
             + ("" if data["owner_known"] else " (the source names none)")]
    lines += [f"  {s['user']:<24} had {s['had'] or '?':<12} -> {s['role'] or 'nothing':<10} "
              f"{s['av_user'] or 'no AV user mapped'}" + ("  (unclear: smallest right)" if s["unclear"] else "")
              for s in data["suggestions"]]
    output.finish("migrate org permissions show", data, "\n".join(lines))


@permissions.command("apply")
@click.argument("job_id")
@click.option("--only", help="One user of the old system.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def permissions_apply(job_id: str, only: str | None, yes: bool) -> None:
    """Grant the suggested roles on the target project."""
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to grant roles.", command="migrate org permissions apply")
        click.confirm(f"Grant the suggested roles of {job_id}?", abort=True)
    data = _call("permissions apply", "POST", f"/api/migration/jobs/{job_id}/permissions/apply",
                 missing="No such job.", json_body={"only": only} if only else {})
    lines = [f"granted {g['role']} to {g['av_user']}" for g in data["granted"]]
    lines += [f"skipped {s['user']}: {s['why']}" for s in data["skipped"]]
    output.finish("migrate org permissions apply", data, "\n".join(lines) or "Nothing to grant.")


@click.command("worker")
@click.option("--server", required=True, help="The registry to take jobs from.")
@click.option("--work", type=click.Path(file_okay=False), help="Folder for the projects being moved.")
@click.option("--name", "worker_name", help="Name of this worker (default: this computer's).")
@click.option("--once", is_flag=True, help="Stop when there is no job left.")
@click.option("--region", envvar="AV_WORKER_REGION", default="", help="Where this computer is, for company region rules.")
def worker_command(server: str, work: str | None, worker_name: str | None, once: bool, region: str) -> None:
    """Run the registry's migration jobs on this computer. The token comes from $AV_API_TOKEN."""
    import re
    import socket

    import requests

    from av_engine.client import VaultClient
    from av_integrations.migration import worker

    token = os.environ.get("AV_API_TOKEN")
    if not token:
        fail(None, "auth_failed", "set AV_API_TOKEN to a token with the migration:write scope",
             command="migrate worker")
    name = re.sub(r"[^A-Za-z0-9._-]", "-", worker_name or socket.gethostname())[:64] or "worker"
    folder = Path(work) if work else Path.home() / ".aether-vault" / "migration-work"

    def say(line: str) -> None:
        if current_output_mode() != "json":
            click.echo(line)

    try:
        done = worker.run(VaultClient(server, token), folder.resolve(), name, once=once, say=say, region=region,
                          isolate=True)
    except KeyboardInterrupt:
        done = 0
    except requests.HTTPError as error:
        fail(None, "validation", f"the registry refused the worker: HTTP {error.response.status_code}",
             command="migrate worker")
    except requests.RequestException:
        fail(None, "unreachable_queued", "Registry unreachable.", command="migrate worker")
    if not output.finish("migrate worker", {"worker": name, "jobs": done}):
        click.echo(f"{done} job(s) done.")


"""av migrate org — many migrations run for an organisation (AV Main): connections, batches, jobs, approval, rights."""
import json as _json
import os
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts


def _run(action: str, operation, request, **hooks):
    return frame.run(operation, request, command=f"migrate org {action}", repo=ensure_repo, **hooks)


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
    limits = {"max_parallel": parallel, "workers": workers, "max_rate": rate, "requests_per_second": per_second}
    data = _run("connection share", area.SHARE_CONNECTION, contracts.ShareConnection(name, limits))
    output.finish("migrate org connection share", data, f"Shared '{name}'. Only a worker that holds a job gets its secret.")


@connection.command("list")
def connection_list() -> None:
    """The registry's connections, without secrets."""
    found = _run("connection list", area.ORG_CONNECTIONS, contracts.Nothing())
    rows = found["connections"]
    output.finish("migrate org connection list", found, "\n".join(f"{r['name']:<20} {r['kind']:<12} {r['url']}" for r in rows) or "No shared connections.")


@connection.command("remove")
@click.argument("name")
def connection_remove(name: str) -> None:
    """Delete a shared connection."""
    data = _run("connection remove", area.REMOVE_ORG_CONNECTION, contracts.OneName(name))
    output.finish("migrate org connection remove", data, f"Removed '{name}'.")


@org.command("discover")
@click.argument("address")
@click.option("--connection", "connection_name", help="One of your `av connection` entries.")
def discover_command(address: str, connection_name: str | None) -> None:
    """List what an organisation holds: github:ORG, gitlab:GROUP, huggingface:AUTHOR, wandb:ENTITY, clearml:,
    mlflow+https://SERVER or a bucket. Nothing is changed."""
    found = _run("discover", area.DISCOVER_ORG, contracts.DiscoverOrg(address, connection_name))
    rows, total = found["found"], found["bytes"]
    lines = [f"{r['kind']:<10} {r['name']:<40} {r['source']}" for r in rows]
    lines.append(f"{len(rows)} found" + (f", {total / 1e9:.2f} GB where the size is known." if total else "."))
    output.finish("migrate org discover", found, "\n".join(lines))


@org.group()
def batch() -> None:
    """Groups of jobs with a time window."""


@batch.command("create")
@click.argument("name")
@click.option("--window", help="Run only between these times, HH:MM-HH:MM in UTC.")
@click.option("--parallel", type=click.IntRange(1, 64), help="Jobs of this batch at once (default 2).")
def batch_create(name: str, window: str | None, parallel: int | None) -> None:
    """Make a batch."""
    data = _run("batch create", area.CREATE_BATCH, contracts.CreateBatch(name, window, parallel))
    output.finish("migrate org batch create", data, f"Batch {data['id']}.")


@batch.command("list")
def batch_list() -> None:
    """Every batch with its job counts."""
    found = _run("batch list", area.LIST_BATCHES, contracts.Nothing())
    rows = found["batches"]
    lines = [f"{r['id']}  {r['name']:<20} {r['window_start'] or 'any'}-{r['window_end'] or 'time'}  "
             + ", ".join(f"{n} {state}" for state, n in r["jobs"].items()) for r in rows]
    output.finish("migrate org batch list", found, "\n".join(lines) or "No batches.")


@batch.command("show")
@click.argument("batch_id")
def batch_show(batch_id: str) -> None:
    """One batch: its window, limit and jobs."""
    found = _run("batch show", area.SHOW_BATCH, contracts.OneBatch(batch_id))
    jobs = found["jobs"]
    lines = [f"{found['name']}: {found['window_start'] or 'any'}-{found['window_end'] or 'time'}, "
             f"{found['max_parallel']} at once", *(_job_line(j) for j in jobs)]
    output.finish("migrate org batch show", found, "\n".join(lines))


@org.command("schedule")
@click.argument("batch_id")
@click.option("--window", help="HH:MM-HH:MM in UTC; without it the batch may run at any time.")
@click.option("--parallel", type=click.IntRange(1, 64))
def schedule(batch_id: str, window: str | None, parallel: int | None) -> None:
    """Change when a batch runs."""
    data = _run("schedule", area.SCHEDULE_BATCH, contracts.ScheduleBatch(batch_id, window, parallel))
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
    request = contracts.AddJob(batch_id, source, target, connection_name, plan_file, repeat)
    data = _run("job add", area.ADD_JOB, request)
    output.finish("migrate org job add", data, f"{data['id']} waits for approval (plan {data['plan_hash'][:12]}).")


@job.command("list")
@click.option("--batch", "batch_id")
@click.option("--state")
def job_list(batch_id: str | None, state: str | None) -> None:
    """Jobs, oldest first."""
    found = _run("job list", area.LIST_JOBS, contracts.ListJobs(batch_id, state))
    rows = found["jobs"]
    output.finish("migrate org job list", found, "\n".join(map(_job_line, rows)) or "No jobs.")


@job.command("show")
@click.argument("job_id")
def job_show(job_id: str) -> None:
    """One job with its history."""
    data = _run("job show", area.SHOW_JOB, contracts.OneJob(job_id))
    lines = [_job_line(data), f"plan {data['plan_hash']}: " + _json.dumps(data["plan"], sort_keys=True)]
    lines += [f"  {e['ts'][:19]} {e['kind']:<14} {e['who']}" for e in data["events"]]
    output.finish("migrate org job show", data, "\n".join(lines))


@org.command("approve")
@click.argument("job_id")
@click.option("--plan-hash", help="Approve only if the plan is still this one.")
@click.option("--yes", is_flag=True, help="Do not ask.")
def approve(job_id: str, plan_hash: str | None, yes: bool) -> None:
    """Approve a job's plan."""
    found = _run("approve", area.JOB_TO_APPROVE, contracts.OneJob(job_id))
    if not (yes or plan_hash):
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --plan-hash or --yes to approve.", command="migrate org approve")
        click.echo(_job_line(found))
        click.echo(_json.dumps(found["plan"], indent=2, sort_keys=True))
        click.confirm("Approve this plan?", abort=True)
    data = _run("approve", area.APPROVE_JOB, contracts.ApproveJob(job_id, plan_hash or found["plan_hash"]))
    output.finish("migrate org approve", data, f"{job_id} approved.")


def _move(command: str, help_text: str):
    def run(job_id: str) -> None:
        data = _run(command, area.MOVE_JOB, contracts.MoveJob(job_id, command))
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
    data = _run("assign", area.ASSIGN_JOB, contracts.AssignJob(job_id, owner))
    output.finish("migrate org assign", data, f"{job_id} belongs to {data['owner']}.")


@org.command("report")
@click.argument("job_id")
def report(job_id: str) -> None:
    """What a job's last run reported."""
    data = _run("report", area.JOB_REPORT, contracts.OneJob(job_id))
    output.finish("migrate org report", data, _json.dumps(data["report"], indent=2, sort_keys=True) if data["report"] else f"{job_id}: no report yet.")


@org.command("summary")
@click.option("--batch", "batch_id", default="", help="Only this batch.")
def summary(batch_id: str) -> None:
    """Progress, data moved and reused, verification, failures and what still depends on the old system."""
    data = _run("summary", area.ORG_SUMMARY, contracts.Summary(batch_id))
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
        found = _run("certificates", area.ORG_CERTIFICATES, contracts.Nothing())
        rows = found["certificates"]
        output.finish("migrate org certificates", found, "\n".join(f"{r['id'][:12]}  {r['result']:<24} {r['project']:<20} {r['job']}" for r in rows)
              or "No certificates.")
        return
    request = contracts.OrgCertificate(certificate_id, str(target) if target else None)
    data = _run("certificates", area.ORG_CERTIFICATE, request)
    output.finish("migrate org certificates", data, f"{data['result']}: signed by {data['signer']}"
          + (f"; written to {target}" if target else ""))


@org.command("dry-run")
def dry_run() -> None:
    """Every open job in the order it would run, with size, time, users, region and what the rules say. Read only."""
    data = _run("dry-run", area.ORG_DRY_RUN, contracts.Nothing())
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
    data = _run("users map", area.MAP_USER, contracts.MapUser(source, foreign_user, username))
    output.finish("migrate org users map", data, f"{source}:{foreign_user} is {username}.")


@users.command("list")
def users_list() -> None:
    """The confirmed matches."""
    found = _run("users list", area.ORG_USERS, contracts.Nothing())
    rows = found["users"]
    output.finish("migrate org users list", found, "\n".join(
        f"{r['source']}:{r['foreign_user']} -> {r['username']}  (by {r['confirmed_by']})" for r in rows)
        or "No users are matched.")


@org.group()
def permissions() -> None:
    """Old access rights turned into suggested AV roles."""


@permissions.command("show")
@click.argument("job_id")
def permissions_show(job_id: str) -> None:
    """The suggested role per user. Nothing is granted."""
    data = _run("permissions show", area.SHOW_PERMISSIONS, contracts.OneJob(job_id))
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
    def confirm() -> None:
        if not yes:
            if current_output_mode() == "json":
                fail(None, "validation", "Pass --yes to grant roles.", command="migrate org permissions apply")
            click.confirm(f"Grant the suggested roles of {job_id}?", abort=True)

    data = _run("permissions apply", area.APPLY_PERMISSIONS, contracts.ApplyPermissions(job_id, only), confirm=confirm)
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

    def say(line: str) -> None:
        if current_output_mode() != "json":
            click.echo(line)

    request = contracts.RunWorker(server, os.environ.get("AV_API_TOKEN") or "", work, worker_name or "", once, region)
    done = frame.run(area.RUN_WORKER, request, command="migrate worker", say=say)
    if not output.finish("migrate worker", done):
        click.echo(f"{done['jobs']} job(s) done.")

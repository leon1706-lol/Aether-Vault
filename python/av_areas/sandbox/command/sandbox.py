"""av sandbox and av replay-actions. The manifest of `--improver` is checked before a job starts; without one the
strictest rules hold. The `local` driver is a plain process, not a sandbox."""
import click

from av_core.errors import EXIT_VALIDATION, AVError
from av_core.jobs import parse_mount
from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts

_DRIVER_NAMES = ("local", "docker", "kubernetes", "slurm")


def _run(operation, request, **hooks):
    return frame.run(operation, request, repo=ensure_repo, **hooks)


def _parse_mount(raw: str):
    try:
        return parse_mount(raw)
    except AVError as refusal:
        fail(None, refusal.code, refusal.message)


def _warn_unisolated(isolation: str) -> None:
    if isolation == "none" and current_output_mode() != "json":
        click.secho("Warning: the local driver runs a plain process on this machine. It is NOT a sandbox: "
                    "no filesystem or network isolation. Use --driver docker, kubernetes or slurm for untrusted commands.",
                    fg="yellow", err=True)


@click.group()
def sandbox() -> None:
    """Pluggable sandbox executor: local/docker/kubernetes/slurm, one protocol."""


@sandbox.command("run")
@click.argument("command", nargs=-1, required=True)
@click.option("--driver", type=click.Choice(_DRIVER_NAMES), required=True,
              help="Where the job runs. `local` is a plain process with NO isolation; use docker, kubernetes or slurm for untrusted work.")
@click.option("--job-id", "job_id", default=None, help="1-63 letters, digits, '_' or '-'. Defaults to a fresh uuid.")
@click.option("--improver", "improver_id", default=None,
              help="Enforce this improver version's tool manifest (default: maximally restrictive).")
@click.option("--mount", "mounts_raw", multiple=True, help='"host:container[:ro|rw]" (repeatable).')
@click.option("--network", type=click.Choice(["none", "bridge"]), default="none", show_default=True)
@click.option("--cpu", "cpu_limit", type=float, default=None)
@click.option("--memory-mb", "memory_limit_mb", type=int, default=None)
@click.option("--gpu", is_flag=True, default=False)
@click.option("--timeout", "timeout_secs", type=int, default=3600, show_default=True)
def sandbox_run(command: tuple, driver: str, job_id: str | None, improver_id: str | None,
                mounts_raw: tuple, network: str, cpu_limit: float | None,
                memory_limit_mb: int | None, gpu: bool, timeout_secs: int) -> None:
    """Run COMMAND inside DRIVER's sandbox. A violation of the improver's tool manifest
    aborts BEFORE anything runs — never a runtime surprise."""
    ensure_repo()  # "not a repository" comes before anything said about the options
    mounts = tuple(_parse_mount(m) for m in mounts_raw)
    done = _run(area.RUN_JOB, contracts.RunJob(command, driver, job_id, improver_id, mounts, network, cpu_limit,
                                               memory_limit_mb, gpu, timeout_secs), on_isolation=_warn_unisolated)
    if output.finish("sandbox run", done):
        if done["state"] == "failed":
            raise SystemExit(EXIT_VALIDATION)
        return
    click.secho(f"[{done['state']}] job {done['job_id']} ({driver})"
               + (f" exit={done['exit_code']}" if done["exit_code"] is not None else ""),
               fg="green" if done["state"] in ("succeeded", "running") else "red")
    if done["state"] == "failed":
        raise SystemExit(EXIT_VALIDATION)


@sandbox.command("status")
@click.argument("job_id")
@click.option("--driver", type=click.Choice(_DRIVER_NAMES), required=True)
def sandbox_status(job_id: str, driver: str) -> None:
    found = _run(area.JOB_STATUS, contracts.OneJob(job_id, driver))
    if output.finish("sandbox status", found):
        return
    click.echo(f"{job_id}: {found['state']}" + (f" (exit {found['exit_code']})" if found["exit_code"] is not None else ""))


@sandbox.command("cancel")
@click.argument("job_id")
@click.option("--driver", type=click.Choice(_DRIVER_NAMES), required=True)
def sandbox_cancel(job_id: str, driver: str) -> None:
    done = _run(area.CANCEL_JOB, contracts.OneJob(job_id, driver))
    if output.finish("sandbox cancel", done):
        return
    click.secho(f"Job {job_id}: {'cancelled' if done['cancelled'] else 'nothing to cancel (not running)'}",
               fg="yellow" if done["cancelled"] else "green")


@sandbox.command("logs")
@click.argument("job_id")
@click.option("--driver", type=click.Choice(_DRIVER_NAMES), required=True)
def sandbox_logs(job_id: str, driver: str) -> None:
    found = _run(area.JOB_LOGS, contracts.OneJob(job_id, driver))
    if output.finish("sandbox logs", found):
        return
    click.echo(found["output"])


def _confirmation(driver_name: str | None, assume_yes: bool):
    def confirm(todo: list) -> None:
        if assume_yes:
            return
        if current_output_mode() == "json":
            fail(None, "validation", "--execute in json mode needs --yes after reviewing the commands.")
        click.secho("About to run, in order:", bold=True)
        for i, action in todo:
            click.echo(f"  #{i}: {' '.join(action['command'])}")
        click.confirm(f"Run these {len(todo)} command(s) on the {driver_name} driver?", abort=True)

    return confirm


@click.command("replay-actions")
@click.argument("target")
@click.option("--execute", is_flag=True, default=False,
              help="Actually re-run each logged action's command (default: print the recorded decision sequence only). "
                   "Needs a log signed by a trusted key and a non-local --driver.")
@click.option("--driver", "driver_name", type=click.Choice([d for d in _DRIVER_NAMES if d != "local"]), default=None,
              help="The isolated driver to run replayed commands on (required with --execute).")
@click.option("--yes", "assume_yes", is_flag=True, default=False, help="Confirm --execute without a prompt (required in json mode).")
def replay_actions(target: str, execute: bool, driver_name: str | None, assume_yes: bool) -> None:
    """Replay agent DECISIONS (todo.md G.31), not just training code — TARGET is an
    action-log id or a run id. Combine with `av env replay <snapshot-id> --execute`
    first for a full environment-plus-decisions reproduction; this command deliberately
    does not auto-chain that heavier step itself."""
    done = _run(area.REPLAY_ACTIONS, contracts.ReplayActions(target, execute, driver_name),
                confirm=_confirmation(driver_name, assume_yes))
    if output.finish("replay-actions", done):
        return
    actions, results = done["actions"], done["executed"]
    click.secho(f"Action log {done['log_id']} ({len(actions)} action(s)):", bold=True)
    for a in actions:
        click.echo(f"  [{a.get('ts', '')}] {a.get('actor', '-')}: {a['action']}")
    if results:
        click.secho("\nReplay results:", bold=True)
        for r in results:
            color = "green" if r["state"] == "succeeded" else "red"
            click.secho(f"  [{r['state']}] #{r['index']} {r['action']} (exit {r['exit_code']})",
                       fg=color)


@sandbox.command("queue")
@click.option("--project", "project_id", default=None)
@click.option("--state", "state_filter", type=click.Choice(
    ["pending", "running", "succeeded", "failed", "cancelled"]), default=None)
def sandbox_queue(project_id: str | None, state_filter: str | None) -> None:
    """List sandbox jobs recorded on the registry — across drivers/machines (todo.md
    G.32's "queue" surface); a `local` job on someone else's laptop has no listing
    capability of its own, this is what makes it visible anyway."""
    found = _run(area.JOB_QUEUE, contracts.JobQueue(project_id, state_filter))
    if output.finish("sandbox queue", found):
        return
    for r in found["jobs"]:
        click.echo(f"  [{r['state']:>9}] {r['id'][:8]} ({r['driver']})")

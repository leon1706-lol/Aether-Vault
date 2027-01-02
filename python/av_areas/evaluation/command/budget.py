"""av budget — compute/storage/step quotas per run or per lineage (v1.3.1, RSI R3:
todo.md D.17). Exit 17 (`budget_exhausted`) is raised when `av budget consume` reports
any dimension now exceeded.
"""

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def budget() -> None:
    """Compute/storage/step quotas, scoped to a run or a whole lineage."""


@budget.command("set")
@click.argument("scope_ref")
@click.option("--scope", type=click.Choice(["run", "lineage"]), default="run", show_default=True)
@click.option("--compute-seconds", "compute_seconds_limit", type=float, default=None)
@click.option("--storage-bytes", "storage_bytes_limit", type=int, default=None)
@click.option("--steps", "step_limit", type=int, default=None)
def budget_set(scope_ref: str, scope: str, compute_seconds_limit: float | None,
              storage_bytes_limit: int | None, step_limit: int | None) -> None:
    """Create a budget account for SCOPE_REF (a run id, or a lineage root run id)."""
    body = _run(area.SET_BUDGET, contracts.SetBudget(scope_ref, scope, compute_seconds_limit, storage_bytes_limit,
                                                    step_limit))
    if output.finish("budget set", body):
        return
    click.secho(f"Budget {body['id']} armed for {scope} '{scope_ref}'.", fg="green")


@budget.command("show")
@click.argument("budget_id")
def budget_show(budget_id: str) -> None:
    row = _run(area.SHOW_BUDGET, contracts.OneBudget(budget_id))
    if output.finish("budget show", row):
        return
    click.secho(f"Budget {row['id']} ({row['scope']}: {row['scope_ref']})", bold=True)
    for dim, used_key, limit_key in (("compute (s)", "compute_seconds_used", "compute_seconds_limit"),
                                     ("storage (bytes)", "storage_bytes_used", "storage_bytes_limit"),
                                     ("steps", "steps_used", "step_limit")):
        limit = row.get(limit_key)
        used = row.get(used_key)
        suffix = f" / {limit}" if limit is not None else " (no limit)"
        click.echo(f"  {dim}: {used}{suffix}")


@budget.command("attach")
@click.argument("budget_id")
@click.option("--run", "run_id", required=True)
def budget_attach(budget_id: str, run_id: str) -> None:
    answer = _run(area.ATTACH_BUDGET, contracts.AttachBudget(budget_id, run_id))
    if output.finish("budget attach", answer):
        return
    click.secho(f"Budget {budget_id} attached to run {run_id}.", fg="green")


@budget.command("consume")
@click.argument("budget_id")
@click.option("--compute-seconds", type=float, default=0)
@click.option("--storage-bytes", type=int, default=0)
@click.option("--steps", type=int, default=0)
@click.option("--auto-stop", "auto_stop", is_flag=True, default=False,
              help="If this spend exhausts the budget, also stop the run (or lineage) it covers.")
def budget_consume(budget_id: str, compute_seconds: float, storage_bytes: int, steps: int, auto_stop: bool) -> None:
    """Record spend against BUDGET_ID. The spend is recorded server-side first either way
    (never lost); if now over any limit, this exits 17 (`budget_exhausted`) with the
    updated budget row in `error.data` so a caller sees what was spent without a second
    round trip."""
    body = _run(area.SPEND_BUDGET, contracts.SpendBudget(budget_id, compute_seconds, storage_bytes, steps, auto_stop))
    if output.finish("budget consume", body):
        return
    click.secho(f"Recorded. compute={body['compute_seconds_used']} "
               f"storage={body['storage_bytes_used']} steps={body['steps_used']}", fg="green")

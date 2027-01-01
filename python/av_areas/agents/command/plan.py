"""av plan: experiment plans (hypotheses, ablations, budget, stop rules), the agent's stated intent for a run."""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail
from av_core.errors import AVError

from .. import area, contracts
from ..service.planning import read_plan


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def plan() -> None:
    """Experiment plans: hypotheses, ablations, budget, stop rules."""


@plan.command("validate")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def plan_validate(file: str) -> None:
    """Structural check only — no network. Missing recommended keys are warnings, not
    hard failures (a plan is a communication tool, not a rigid schema)."""
    found = _run(area.CHECK_PLAN, contracts.PlanFile(file))
    if output.finish("plan validate", found):
        return
    if found["problems"]:
        click.secho("Issues:", fg="yellow")
        for problem in found["problems"]:
            click.echo(f"  - {problem}")
    else:
        click.secho("Plan document looks complete.", fg="green")


@plan.command("create")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def plan_create(file: str) -> None:
    """Register FILE as a new plan object."""
    ensure_repo()
    try:
        document = read_plan(file)
    except AVError as bad:
        fail(None, bad.code, bad.message)
    body = _run(area.CREATE_PLAN, contracts.CreatePlan(document))
    if output.finish("plan create", body):
        return
    click.secho(f"Plan {body['id']} created.", fg="green")


@plan.command("show")
@click.argument("plan_id")
def plan_show(plan_id: str) -> None:
    row = _run(area.SHOW_PLAN, contracts.OnePlan(plan_id))
    if output.finish("plan show", row):
        return
    click.secho(f"Plan {row['id']}", bold=True)
    click.echo(json.dumps(row["document"], indent=2))


@plan.command("attach")
@click.argument("plan_id")
@click.option("--run", "run_id", required=True)
def plan_attach(plan_id: str, run_id: str) -> None:
    answer = _run(area.ATTACH_PLAN, contracts.AttachPlan(plan_id, run_id))
    if output.finish("plan attach", answer):
        return
    click.secho(f"Plan {plan_id} attached to run {run_id}.", fg="green")

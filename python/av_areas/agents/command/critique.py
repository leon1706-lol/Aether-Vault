"""av critique: structured objections on a change set or an improver version. The reviewer gate itself, `av review`,
is part of the evaluation area."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts

_TARGET_TYPES = ("change_set", "improver")


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def critique() -> None:
    """Structured objections attached to a change set or an improver version."""


@critique.command("add")
@click.argument("target_id")
@click.argument("objection")
@click.option("--target-type", type=click.Choice(_TARGET_TYPES), default="improver", show_default=True)
def critique_add(target_id: str, objection: str, target_type: str) -> None:
    body = _run(area.ADD_CRITIQUE, contracts.AddCritique(target_id, objection, target_type))
    if output.finish("critique add", body):
        return
    click.secho(f"Critique {body['id'][:8]} raised on {target_type}:{target_id}.", fg="yellow")


@critique.command("list")
@click.option("--target-type", type=click.Choice(_TARGET_TYPES), default=None)
@click.option("--target", "target_id", default=None)
@click.option("--status", type=click.Choice(["open", "resolved", "waived"]), default=None)
def critique_list(target_type: str | None, target_id: str | None, status: str | None) -> None:
    found = _run(area.LIST_CRITIQUES, contracts.ListCritiques(target_type, target_id, status))
    if output.finish("critique list", found):
        return
    for r in found["critiques"]:
        click.echo(f"  [{r['status']:>8}] {r['id'][:8]} ({r['target_type']}:{r['target_id'][:8]}): {r['objection']}")


@critique.command("resolve")
@click.argument("critique_id")
@click.option("--resolution", default=None, help="How the objection was addressed.")
def critique_resolve(critique_id: str, resolution: str | None) -> None:
    body = _run(area.FINISH_CRITIQUE, contracts.FinishCritique(critique_id, "resolve", resolution))
    if output.finish("critique resolve", body):
        return
    click.secho(f"Critique {critique_id} resolved.", fg="green")


@critique.command("waive")
@click.argument("critique_id")
@click.option("--resolution", required=True, help="Why the objection is being overridden.")
def critique_waive(critique_id: str, resolution: str) -> None:
    """Waiving (unlike resolving) means the objection STANDS but is deliberately
    overridden — requires the `review` scope, always audited."""
    body = _run(area.FINISH_CRITIQUE, contracts.FinishCritique(critique_id, "waive", resolution))
    if output.finish("critique waive", body):
        return
    click.secho(f"Critique {critique_id} waived: {resolution}", fg="yellow")

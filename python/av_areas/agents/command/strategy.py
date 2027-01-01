"""av strategy: a searchable record across lineages of what worked and what failed."""
import json

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts

_OUTCOMES = ("worked", "failed", "inconclusive")


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def strategy() -> None:
    """Searchable cross-lineage record: technique, hyperparameters, data mix, outcome."""


@strategy.command("add")
@click.argument("technique")
@click.option("--outcome", type=click.Choice(_OUTCOMES), required=True)
@click.option("--hyperparameters", default=None, help="JSON object string.")
@click.option("--data-mix", default=None, help="JSON object string.")
@click.option("--run", "run_ids", multiple=True, help="Run id this entry is evidenced by (repeatable).")
def strategy_add(technique: str, outcome: str, hyperparameters: str | None, data_mix: str | None,
                 run_ids: tuple) -> None:
    ensure_repo()
    try:
        parameters = json.loads(hyperparameters) if hyperparameters else None
        mix = json.loads(data_mix) if data_mix else None
    except json.JSONDecodeError as exc:
        fail(None, "validation", f"--hyperparameters/--data-mix must be valid JSON: {exc}")
    body = _run(area.ADD_STRATEGY, contracts.AddStrategy(technique, outcome, parameters, mix, run_ids))
    if output.finish("strategy add", body):
        return
    click.secho(f"Strategy entry {body['id'][:8]} recorded ({outcome}: {technique}).", fg="green")


@strategy.command("search")
@click.option("--technique", default=None)
@click.option("--outcome", type=click.Choice(_OUTCOMES), default=None)
@click.option("--q", "query", default=None, help="Substring match over technique, outcome and hyperparameters.")
@click.option("--project", "project_id", default=None)
def strategy_search(technique: str | None, outcome: str | None, query: str | None,
                    project_id: str | None) -> None:
    found = _run(area.SEARCH_STRATEGY, contracts.SearchStrategy(technique, outcome, query, project_id))
    if output.finish("strategy search", found):
        return
    for r in found["entries"]:
        click.echo(f"  [{r['outcome']:>12}] {r['technique']} ({len(r['run_ids'])} run(s))")


@strategy.command("show")
@click.argument("entry_id")
@click.option("--project", "project_id", default=None)
def strategy_show(entry_id: str, project_id: str | None) -> None:
    """No dedicated GET-by-id endpoint — searches with no filter and picks the match, since
    the table is small enough that a full scan is cheap and this keeps the server surface
    minimal (one query endpoint, not two)."""
    match = _run(area.SHOW_STRATEGY, contracts.OneStrategy(entry_id, project_id))
    if output.finish("strategy show", match):
        return
    click.secho(f"{match['technique']} — {match['outcome']}", bold=True)
    click.echo(json.dumps(match, indent=2))

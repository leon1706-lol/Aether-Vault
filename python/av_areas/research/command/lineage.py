"""av lineage / av search — causal run graphs + cross-run structured search (v1.3.1,
RSI R4: todo.md E.21/E.24).
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def lineage() -> None:
    """Causal run graphs: explicit "this change caused that metric delta" links."""


@lineage.command("link")
@click.option("--cause-type", type=click.Choice(["change_set", "commit"]), required=True)
@click.option("--cause", "cause_ref", required=True, help="A change_set id or commit hash.")
@click.option("--metric", "effect_metric", required=True)
@click.option("--delta", "effect_delta", type=float, default=None)
@click.option("--verified", is_flag=True, default=False,
              help="Mark this link as independently verified, not just agent-claimed.")
def lineage_link(cause_type: str, cause_ref: str, effect_metric: str, effect_delta: float | None,
                 verified: bool) -> None:
    request = contracts.LinkCause(cause_type, cause_ref, effect_metric, effect_delta, verified)
    link = frame.run(area.LINK, request, repo=ensure_repo)
    if output.finish("lineage link", link):
        return
    click.secho(f"Causal link {link['id']} recorded: {cause_ref[:8]} -> {effect_metric}"
               + (f" ({effect_delta:+g})" if effect_delta is not None else ""), fg="green")


@lineage.command("show")
@click.option("--cause", "cause_ref", default=None)
@click.option("--project", "project_id", default=None)
def lineage_show(cause_ref: str | None, project_id: str | None) -> None:
    found = frame.run(area.SHOW_LINKS, contracts.ShowLinks(cause_ref, project_id), repo=ensure_repo)
    if output.finish("lineage show", found):
        return
    for r in found["causal_links"]:
        verified_mark = "✓" if r["verified"] else " "
        click.echo(f"  [{verified_mark}] {r['cause_ref'][:8]} -> {r['effect_metric']}"
                  + (f" ({r['effect_delta']:+g})" if r["effect_delta"] is not None else ""))


@click.group()
def search() -> None:
    """Structured cross-run/lineage queries."""


@search.command("runs")
@click.option("--metric", required=True)
@click.option("--direction", type=click.Choice(["up", "down"]), default="up", show_default=True)
@click.option("--min-delta", type=float, default=0.0, show_default=True)
@click.option("--project", "project_id", default=None)
def search_runs(metric: str, direction: str, min_delta: float, project_id: str | None) -> None:
    """e.g. `av search runs --metric eval_acc --direction up` — every run whose METRIC
    moved DIRECTION relative to its parent run's latest value for that metric."""
    request = contracts.SearchRuns(metric, direction, min_delta, project_id)
    found = frame.run(area.SEARCH_RUNS, request, repo=ensure_repo)
    if output.finish("search runs", found):
        return
    matches = found["matches"]
    if not matches:
        click.secho("No matching runs.", fg="yellow")
        return
    for m in matches:
        click.echo(f"  {m['run_id'][:8]}  {m['metric']}: {m['parent_value']} -> {m['value']} "
                  f"({m['delta']:+g})")

"""av strategy — searchable cross-lineage record of what worked/failed (v1.3.1, RSI R4:
todo.md E.22). Beyond `.avh` context-memory notes (per-repo, not cross-run-queryable).
"""
import json

import click

from av_engine.repo import load_config

from .core import ensure_repo, fail
from . import online
from . import output

_WHY = "strategy memory is server-authoritative."


@click.group()
def strategy() -> None:
    """Searchable cross-lineage record: technique, hyperparameters, data mix, outcome."""


@strategy.command("add")
@click.argument("technique")
@click.option("--outcome", type=click.Choice(["worked", "failed", "inconclusive"]), required=True)
@click.option("--hyperparameters", default=None, help="JSON object string.")
@click.option("--data-mix", default=None, help="JSON object string.")
@click.option("--run", "run_ids", multiple=True, help="Run id this entry is evidenced by (repeatable).")
def strategy_add(technique: str, outcome: str, hyperparameters: str | None, data_mix: str | None,
                 run_ids: tuple) -> None:
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = online.require(repo_root, _WHY)
    try:
        hp = json.loads(hyperparameters) if hyperparameters else None
        dm = json.loads(data_mix) if data_mix else None
    except json.JSONDecodeError as exc:
        fail(None, "validation", f"--hyperparameters/--data-mix must be valid JSON: {exc}")
    body = online.call(client, "post", "/api/strategy", failed="Registry rejected the strategy entry", json={
        "project_id": cfg["project_id"], "technique": technique, "outcome": outcome,
        "hyperparameters": hp, "data_mix": dm, "run_ids": list(run_ids),
    })
    if output.finish("strategy add", body):
        return
    click.secho(f"Strategy entry {body['id'][:8]} recorded ({outcome}: {technique}).", fg="green")


@strategy.command("search")
@click.option("--technique", default=None)
@click.option("--outcome", type=click.Choice(["worked", "failed", "inconclusive"]), default=None)
@click.option("--q", "query", default=None, help="Substring match over technique, outcome and hyperparameters.")
@click.option("--project", "project_id", default=None)
def strategy_search(technique: str | None, outcome: str | None, query: str | None,
                    project_id: str | None) -> None:
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = online.require(repo_root, _WHY)
    params = {"project_id": project_id or cfg.get("project_id")}
    if technique:
        params["technique"] = technique
    if outcome:
        params["outcome"] = outcome
    if query:
        params["q"] = query
    rows = (online.look(client, "/api/strategy", params=params) or {}).get("entries", [])
    if output.finish("strategy search", {"entries": rows}):
        return
    for r in rows:
        click.echo(f"  [{r['outcome']:>12}] {r['technique']} ({len(r['run_ids'])} run(s))")


@strategy.command("show")
@click.argument("entry_id")
@click.option("--project", "project_id", default=None)
def strategy_show(entry_id: str, project_id: str | None) -> None:
    """No dedicated GET-by-id endpoint — searches with no filter and picks the match, since
    the table is small enough that a full scan is cheap and this keeps the server surface
    minimal (one query endpoint, not two)."""
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = online.require(repo_root, _WHY)
    rows = (online.look(client, "/api/strategy", params={"project_id": project_id or cfg.get("project_id")}) or {}).get("entries", [])
    match = next((r for r in rows if r["id"] == entry_id), None)
    if not match:
        fail(None, "validation", f"Unknown strategy entry: {entry_id}")
    if output.finish("strategy show", match):
        return
    click.secho(f"{match['technique']} — {match['outcome']}", bold=True)
    click.echo(json.dumps(match, indent=2))

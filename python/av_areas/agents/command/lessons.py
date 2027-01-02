"""av lessons: the distilled "what we believe now" document, content-addressed and revised freely."""
import json
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def lessons() -> None:
    """The distilled, versioned "what we believe now" document."""


@lessons.command("update")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
def lessons_update(file: str) -> None:
    """Publish FILE as the new current lessons version."""
    ensure_repo()
    try:
        document = json.loads(Path(file).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(None, "validation", f"{file} is not valid JSON: {exc}")
    body = _run(area.UPDATE_LESSONS, contracts.UpdateLessons(document))
    if output.finish("lessons update", body):
        return
    click.secho(f"Lessons updated ({body['id'][:8]}).", fg="green")


@lessons.command("show")
@click.option("--project", "project_id", default=None)
def lessons_show(project_id: str | None) -> None:
    """Show the CURRENT (latest) lessons document."""
    row = _run(area.CURRENT_LESSONS, contracts.CurrentLessons(project_id))
    if output.finish("lessons show", row):
        return
    if row is None:
        click.secho("No lessons published for this project yet.", fg="yellow")
        return
    click.echo(json.dumps(row["document"], indent=2))


@lessons.command("search")
@click.argument("query")
@click.option("--project", "project_id", default=None)
@click.option("--limit", type=click.IntRange(1, 200), default=20, show_default=True)
def lessons_search(query: str, project_id: str | None, limit: int) -> None:
    """Find the lessons versions whose document mentions QUERY (case-insensitive), newest first."""
    found = _run(area.SEARCH_LESSONS, contracts.SearchLessons(query, project_id, limit))
    if output.finish("lessons search", found):
        return
    if not found["lessons"]:
        click.secho("No lessons version mentions that.", fg="yellow")
        return
    for row in found["lessons"]:
        click.echo(f"  {row['id'][:8]}  {row.get('created_at') or '-'}  {row['object_id'][:12]}")

"""av context: the agent's context memory. Notes only grow (`.av/context/memory.jsonl`), so a successor reads its
predecessor's intent; `export` renders the whole `.avh` document or a slice of it."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def context() -> None:
    """Agent context memory: notes, validation, diffing, and export of the .avh."""


def _line(entry: dict) -> str:
    return f"[{(entry.get('ts') or '')[:19]}] {entry.get('agent') or '?'}: {entry.get('note')}"


@context.command()
@click.argument("note")
@click.option("--agent", default=None, help="Who wrote this note (defaults to AV_AUTHOR).")
def note(note: str, agent: str | None) -> None:
    """Append an immutable note to the repo's agent memory."""
    done = _run(area.ADD_NOTE, contracts.Note(note, agent))
    if output.finish("context note", done):
        return
    click.secho(f"Noted ({len(done['entry']['note'])} chars). Memory now carries the note forward.", fg="green")


@context.command()
@click.argument("query")
@click.option("--run", "run_id_filter", default=None, help="Only notes written under this run id.")
@click.option("--since", "since_ts", default=None,
              help="Only notes at/after this ISO-8601 timestamp.")
@click.option("--case-sensitive", is_flag=True, default=False)
def search(query: str, run_id_filter: str | None, since_ts: str | None, case_sensitive: bool) -> None:
    """Search context-memory notes by substring. Plain substring match, no full-text
    index; --run and --since narrow first, then QUERY filters what's left."""
    found = _run(area.SEARCH_NOTES, contracts.SearchNotes(query, run_id_filter, since_ts, case_sensitive))
    if output.finish("context search", found):
        return
    if not found["matches"]:
        click.secho(f"No notes match {query!r}.", fg="yellow")
        return
    for entry in found["matches"]:
        run_suffix = f"  [run {entry['run_id'][:8]}…]" if entry.get("run_id") else ""
        click.echo(_line(entry) + run_suffix)


@context.command()
def show() -> None:
    """Print all remembered notes, oldest first."""
    found = _run(area.LIST_NOTES, contracts.Nothing())
    if output.finish("context show", found):
        return
    if not found["notes"]:
        click.secho("No notes yet — `av context note \"...\"` starts the memory.", fg="yellow")
        return
    for entry in found["notes"]:
        click.echo(_line(entry))


@context.command()
def validate() -> None:
    """Structurally validate handoff.avh against the v2 shape."""
    found = _run(area.VALIDATE_HANDOFF, contracts.Nothing())
    if output.finish("context validate", found):
        return
    if found["problems"]:
        for problem in found["problems"]:
            click.secho(f"  problem: {problem}", fg="red")
        raise SystemExit(1)
    click.secho("handoff.avh matches the v2 structural contract.", fg="green")


@context.command()
@click.option("--against", "against_path", default=None,
              help="Compare against this .avh file (default: the Aether-Handoff snapshot before latest).")
def diff(against_path: str | None) -> None:
    """Diff the current .avh v2 document against a previous one (sections + notes + metrics)."""
    result = _run(area.COMPARE_HANDOFF, contracts.CompareHandoff(against_path))
    if output.finish("context diff", result):
        return
    click.secho(f"context diff vs {result['against']}:", bold=True)
    for added in result["notes_added"]:
        click.secho(f"  + note: {added}", fg="green")
    for key, change in result["metrics_changed"].items():
        click.secho(f"  ~ metric {key}: {change['from']} → {change['to']}", fg="yellow")
    if result.get("files_added") or result.get("files_changed") or result.get("files_removed"):
        click.echo(f"  files: +{result['files_added']} ~{result['files_changed']} "
                   f"-{result['files_removed']}")
    if result["replay_changed"]:
        click.secho("  ~ replay recipe changed", fg="yellow")


@context.command()
@click.option("--format", "fmt", type=click.Choice(["avh", "md", "json"]), default="json",
              show_default=True)
@click.option("--out", default=None, help="Write to file instead of stdout.")
def export(fmt: str, out: str | None) -> None:
    """Export the current .avh v2 document (freshly built)."""
    done = _run(area.EXPORT_CONTEXT, contracts.ExportContext(fmt, out))
    # `--format` is this command's own content type, apart from `--output json`: the envelope is used either way
    if output.finish("context export", done):
        return
    if out:
        click.secho(f"Wrote {out}", fg="green")
        return
    click.echo(done["document"])

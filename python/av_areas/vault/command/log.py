"""`av log` and `av list-meta`."""
import click

from av_cli import output
from av_cli.core import current_output_mode, emit_json, ensure_repo, fail
from av_core.errors import AVError

from ..service import log as history_log


@click.command()
@click.option("--limit", default=30, show_default=True, help="Maximum commits to show.")
@click.option("--branch", default=None,
              help="Start from this branch's tip instead of HEAD.")
@click.option("--all", "show_all", is_flag=True,
              help="List every local commit across all branches (newest first).")
def log(limit: int, branch: str | None, show_all: bool) -> None:
    """Show local commit history, newest first."""
    from av_engine import history

    try:
        data = history_log.entries(ensure_repo(), limit, branch, show_all)
    except AVError as exc:
        fail(None, exc.code, exc.message, command="log")
    if current_output_mode() == "json":
        emit_json(None, "log", data=data)
        return
    if not data["commits"]:
        click.secho("No commits yet.", fg="yellow")
        return
    for commit in data["commits"]:
        click.echo(history.format_log_line(commit, commit["decorations"], commit["is_head"]))
        meta = history.format_meta_line(commit)
        if meta:
            click.echo(meta)


@click.command("list-meta")
def list_meta() -> None:
    """Display all registered tag labels and metric keys for this repository."""
    from av_cli import frame

    from .. import area, contracts

    data = frame.run(area.LIST_META, contracts.Nothing(), repo=ensure_repo, command="list-meta")
    if output.finish("list-meta", data):
        return

    click.secho("\n─── Registered Metadata ───", bold=True)

    if data["tags"]:
        click.secho("\n  Tags:", fg="cyan")
        for t in sorted(data["tags"]):
            click.echo(f"    • {t}")
    else:
        click.echo("\n  Tags: (none)")

    if data["metrics"]:
        click.secho("\n  Metric Keys:", fg="cyan")
        for m in sorted(data["metrics"]):
            click.echo(f"    • {m}")
    else:
        click.echo("\n  Metric Keys: (none)")

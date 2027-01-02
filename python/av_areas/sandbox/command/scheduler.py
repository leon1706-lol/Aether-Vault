"""av scheduler: what an outside scheduler needs. It sees what runs (`av scheduler queue`) and stops what it decides
to stop (`av run stop`); a stop is a `run` event, which `av watch` already reads."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def scheduler() -> None:
    """External scheduler hooks: what's running, right now."""


@scheduler.command("queue")
@click.option("--project", "project_id", default=None)
def scheduler_queue(project_id: str | None) -> None:
    """List runs currently in flight (status == running) for a scheduler to act on."""
    found = frame.run(area.RUN_QUEUE, contracts.RunQueue(project_id), repo=ensure_repo)
    if output.finish("scheduler queue", found):
        return
    rows = found["queue"]
    if not rows:
        click.secho("Nothing currently running.", fg="yellow")
        return
    for r in rows:
        ms = r.get("metrics_summary") or {}
        tail = ", ".join(f"{k}={v}" for k, v in list(ms.items())[:3])
        click.echo(f"  {r['id'][:8]}  {(r.get('name') or '-'):<20} {tail}")

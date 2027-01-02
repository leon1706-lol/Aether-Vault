"""av watch — commits new and changed checkpoints by itself, for continuous training loops."""
import json

import click

from av_cli import frame
from av_cli.core import compression_option, ensure_repo, json_envelope
from av_core.outputmode import current_output_mode

from .. import area, contracts


@click.command()
@compression_option
@click.option("--glob", "pattern", default="*.ckpt", show_default=True,
              help="fnmatch pattern (relative paths) to watch.")
@click.option("--interval", default=10.0, show_default=True, help="Scan interval seconds.")
@click.option("--debounce", default=5.0, show_default=True,
              help="A file must be stable for this many seconds before committing.")
@click.option("--max-commits", default=0, type=int,
              help="Stop after N commits (0 = run until Ctrl+C).")
def watch(pattern: str, interval: float, debounce: float, max_commits: int) -> None:
    """Watch for new/changed checkpoints and commit them automatically.

    Built for high-frequency loops without framework plugins: point it at a directory
    pattern and every artifact matching GLOB gets staged + committed (upload deferred)
    as soon as its size/mtime stops changing for DEBOUNCE seconds. Ctrl+C exits; the
    offline queue keeps everything safe until `av push`.
    """
    ensure_repo()
    json_mode = current_output_mode() == "json"

    def envelope(data: dict) -> None:
        # the one documented streaming command: one envelope per line for each commit, and one when it stops
        click.echo(json.dumps(json_envelope("watch", data=data)))

    def report(event: str, data: dict) -> None:
        if json_mode:
            if event == "auto_commit":
                envelope({"event": event, **data})
        elif event == "started":
            mode = "watchdog events" if data["watchdog"] else "polling"
            click.secho(f"Watching '{pattern}' every {interval:.0f}s (debounce {debounce:.0f}s, {mode}) — Ctrl+C to stop.",
                        fg="cyan")
        elif event == "new":
            click.secho(f"[watch] new content: {data['path']}", fg="yellow")

    done = frame.run(area.WATCH, contracts.Watch(pattern, interval, debounce, max_commits, silent_commits=json_mode),
                     command="watch", repo=ensure_repo, report=report)
    if json_mode:
        envelope({"event": "stopped", **done})
    elif done["reason"] == "max_commits_reached":
        click.secho(f"[watch] reached --max-commits={max_commits}; {done['commits_made']} auto-commit(s) this session.",
                    fg="cyan")
    else:
        click.secho(f"\n[watch] stopped — {done['commits_made']} auto-commit(s) this session.", fg="cyan")

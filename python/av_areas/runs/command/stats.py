"""av stats — measured numbers about this repository."""
from __future__ import annotations

import click

from av_cli.core import ensure_repo
from av_cli import output


@click.command(name="stats")
@click.option("--savings", is_flag=True, help="What storing each piece only once has saved here.")
@click.option("--hints", type=click.Choice(["on", "off"]), help="Turn upgrade tips on or off (they never show in CI).")
def stats_command(savings: bool, hints: str | None) -> None:
    """Numbers measured from this repository."""
    from av_engine import hints as tips

    from av_cli.savings import measure

    if hints:
        tips.set_enabled(hints == "on")
        if not output.finish("stats", {"hints": hints}):
            click.echo(f"Upgrade tips are {hints}.")
        return
    data = measure(ensure_repo())
    if output.finish("stats", data):
        return
    click.echo(f"{data['commits']} commits, {data['file_versions']} file versions, "
               f"{output.size_text(data['stored_bytes'])} of distinct data.")
    if savings:
        click.echo(f"Full copies would take {output.size_text(data['full_copy_bytes'])}: "
                   f"saved {output.size_text(data['saved_bytes'])} ({data['saved_percent']}%).")

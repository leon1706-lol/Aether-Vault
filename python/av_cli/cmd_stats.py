"""av stats — measured numbers about this repository."""
from __future__ import annotations

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


@click.command(name="stats")
@click.option("--savings", is_flag=True, help="What storing each piece only once has saved here.")
@click.option("--hints", type=click.Choice(["on", "off"]), help="Turn upgrade tips on or off (they never show in CI).")
def stats_command(savings: bool, hints: str | None) -> None:
    """Numbers measured from this repository."""
    from av_engine import hints as tips
    from .savings import measure

    if hints:
        tips.set_enabled(hints == "on")
        if current_output_mode() == "json":
            emit_json(None, "stats", data={"hints": hints})
        else:
            click.echo(f"Upgrade tips are {hints}.")
        return
    data = measure(ensure_repo())
    if current_output_mode() == "json":
        emit_json(None, "stats", data=data)
        return
    click.echo(f"{data['commits']} commits, {data['file_versions']} file versions, "
               f"{_size(data['stored_bytes'])} of distinct data.")
    if savings:
        click.echo(f"Full copies would take {_size(data['full_copy_bytes'])}: "
                   f"saved {_size(data['saved_bytes'])} ({data['saved_percent']}%).")

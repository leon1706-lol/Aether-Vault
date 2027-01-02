"""`av fetch`."""
import click

from av_cli import frame
from av_cli.core import compression_option, emit_json, ensure_repo, output_is_json

from .. import area, contracts


@click.command("fetch")
@compression_option
@click.argument("paths", nargs=-1)
@click.option("--layer", "layer_names", multiple=True, metavar="NAME",
              help="Restrict a layer-split entry to just these named layers (repeatable). "
                   "Requires exactly one PATH — the single-layer partial-fetch capability "
                   "no other tool in the benchmark suite has (see benchmarks/README.md).")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to fetch from: a name from `av remote list` (default: origin).")
@click.option("--all", "fetch_all", is_flag=True, default=False,
              help="Prefetch every object HEAD's tree references, ignoring PATHS.")
def fetch(paths: tuple, layer_names: tuple, remote_name: str | None, fetch_all: bool) -> None:
    """Download the objects one or more tracked paths need at HEAD into `.av/objects`,
    without touching the working tree. Warms the local object store before an offline
    session, or fetches just one named layer of a large layer-split checkpoint --
    `checkout`/`stash pop`/`merge` already do this transparently as needed, so `fetch` is
    for pre-staging bytes ahead of time, not a prerequisite for them.
    """
    ctx = click.get_current_context(silent=True)
    data = frame.run(area.FETCH, contracts.Fetch(paths, layer_names, remote_name, fetch_all), repo=ensure_repo,
                     command="fetch")
    if output_is_json(ctx):
        emit_json(ctx, "fetch", data=data)
        return
    if not data["fetched"]:
        click.secho(f"Nothing to fetch — {data['already_local']} object(s) already local.", fg="green")
        return
    click.secho(
        f"Fetched {len(data['fetched'])} object(s), {data['bytes']:,} bytes "
        f"({data['already_local']} already local).", fg="green",
    )

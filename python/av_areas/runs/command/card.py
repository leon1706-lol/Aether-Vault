"""`av card`: a model or data card for a commit. The work is in `service/reports.py`."""
import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


@click.group()
def card() -> None:
    """Model and data cards generated from the vault's own records."""


def _make(kind: str, ref: str, out_path: str | None, commit_it: bool, inspect: bool, max_inspect_mb: int) -> None:
    request = contracts.MakeCard(kind=kind, ref=ref, out=out_path, commit=commit_it, inspect=inspect,
                                 max_inspect_mb=max_inspect_mb)
    data = frame.run(area.CARD, request, ensure_repo())
    if current_output_mode() == "json":
        emit_json(None, f"card {kind}", data=data)
        return
    committed = data.get("committed")
    if "path" in data:
        click.secho(f"Wrote {data['path']}" + (f" and committed it as {committed[:7]}" if committed else ""), fg="green")
    else:
        click.echo(data["markdown"])


def _options(fn):
    for option in reversed([
        click.argument("ref", default="HEAD"),
        click.option("--out", "out_path", type=click.Path(dir_okay=False), default=None, help="Write the card here instead of stdout."),
        click.option("--commit", "commit_it", is_flag=True, help="Commit the card file (defaults --out to <KIND>_CARD.md)."),
        click.option("--inspect/--no-inspect", "inspect", default=True, show_default=True,
                     help="Look inside the files for shapes, parameter counts and row counts."),
        click.option("--max-inspect-mb", type=int, default=256, show_default=True,
                     help="Skip looking inside files larger than this."),
    ]):
        fn = option(fn)
    return fn


@card.command("model")
@_options
def card_model(ref: str, out_path: str | None, commit_it: bool, inspect: bool, max_inspect_mb: int) -> None:
    """Model card for REF (default HEAD): metrics, parameter counts, environment, code."""
    _make("model", ref, out_path, commit_it, inspect, max_inspect_mb)


@card.command("data")
@_options
def card_data(ref: str, out_path: str | None, commit_it: bool, inspect: bool, max_inspect_mb: int) -> None:
    """Data card for REF (default HEAD): files, shapes, dtypes, row counts."""
    _make("data", ref, out_path, commit_it, inspect, max_inspect_mb)

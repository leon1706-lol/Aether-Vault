"""`av units`: convert units and check that metrics carry the units you expect (a metric's unit is its sibling
`<key>__unit`, as in `av commit --metric alt=11000 --metric alt__unit=m`). The work is in `service/reports.py`."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def units() -> None:
    """Unit conversion and dimensional checks for metrics."""


@units.command("convert")
@click.argument("value", type=float)
@click.argument("src")
@click.argument("dst")
def units_convert(value: float, src: str, dst: str) -> None:
    """Convert VALUE from unit SRC to unit DST (e.g. 36000 ft m)."""
    data = frame.run(area.CONVERT_UNITS, contracts.ConvertUnits(value, src, dst))
    if output.finish("units convert", data):
        return
    click.echo(f"{value:g} {src} = {data['result']:.10g} {dst}")


@units.command("check")
@click.option("--expect", "expected", multiple=True, required=True, metavar="KEY=UNIT",
              help="A metric and the unit (or any unit of the same dimension) it must be in. Repeatable.")
@click.option("--file", "metrics_file", type=click.Path(exists=True, dir_okay=False), default=None,
              help="A flat JSON object of metrics (with optional KEY__unit siblings) instead of a commit.")
@click.option("--commit", "ref", default=None, help="Commit to read metrics from (default: HEAD).")
def units_check(expected: tuple, metrics_file: str | None, ref: str | None) -> None:
    """Check that each expected metric exists, has a unit, and that unit has the expected dimension."""
    request = contracts.CheckUnits(expected=expected, file=metrics_file, ref=ref)
    data = frame.run(area.CHECK_UNITS, request, repo=ensure_repo)
    if output.finish("units check", data):
        return
    for r in data["rows"]:
        note = f" -> {r['converted']:.6g} {r['expected']}" if r["status"] == "converted" else ""
        click.echo(f"  {r['status']:<10} {r['key']} = {r['value']} {r['unit']}{note}")

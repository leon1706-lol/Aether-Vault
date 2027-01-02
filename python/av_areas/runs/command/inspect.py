"""`av inspect`: what is inside a data file or a committed version of it. The work is in `service/reports.py`."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.command("inspect")
@click.argument("target")
@click.option("--stats/--no-stats", default=True, show_default=True, help="Compute min/max/mean/std and NaN/Inf counts (streamed, bounded memory).")
@click.option("--units", "show_units", is_flag=True, help="Also resolve each array's units attribute to its physical dimension (needs the sci extra).")
@click.option("--match", "pattern", default=None, help="Only arrays whose name matches this glob (e.g. 'layers.*.weight').")
@click.option("--max-arrays", type=int, default=200, show_default=True, help="Show at most this many arrays.")
def inspect_cmd(target: str, stats: bool, show_units: bool, pattern: str | None, max_arrays: int) -> None:
    """List the arrays in TARGET (a file, or REF:path for a committed one) with shapes, dtypes, units and statistics."""
    request = contracts.InspectFile(target=target, stats=stats, units=show_units, match=pattern, max_arrays=max_arrays)
    data = frame.run(area.INSPECT, request, repo=ensure_repo)
    if output.finish("inspect", data):
        return
    rows = data["arrays"]
    click.secho(f"{target}  [{data['format']}, {data['size_bytes']:,} bytes, {data['arrays_total']} arrays, "
                f"{data['elements']:,} elements]", bold=True)
    for key, value in list(data["info"].items()) + list(data["attrs"].items())[:10]:
        click.echo(f"  {key}: {value}")
    for row in rows:
        shape = "x".join(str(s) for s in row["shape"]) or "scalar"
        line = f"  {row['name']:<40} {shape:<18} {row['dtype']:<10}"
        if row["units"]:
            line += f" [{row['units']}]"
        if "mean" in row:
            line += f"  min {row['min']:.4g}  max {row['max']:.4g}  mean {row['mean']:.4g}  std {row['std']:.4g}"
        if row.get("nan") or row.get("inf"):
            line += click.style(f"  nan={row['nan']} inf={row['inf']}", fg="red")
        click.echo(line)
    if data["arrays_matched"] > len(rows):
        click.echo(f"  ... {data['arrays_matched'] - len(rows)} more (raise --max-arrays or narrow with --match)")

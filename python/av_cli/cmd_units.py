"""`av units` (V1.8.0): convert between units and check that recorded metrics carry the units
you expect. A metric's unit is its sibling `<key>__unit` metric (`av commit --metric alt=11000
--metric alt__unit=m`), so no commit-format change is involved."""
import json
from pathlib import Path

import click

from .core import current_output_mode, emit_json, ensure_repo, fail


@click.group()
def units() -> None:
    """Unit conversion and dimensional checks for metrics."""


@units.command("convert")
@click.argument("value", type=float)
@click.argument("src")
@click.argument("dst")
def units_convert(value: float, src: str, dst: str) -> None:
    """Convert VALUE from unit SRC to unit DST (e.g. 36000 ft m)."""
    from .sci import formats
    from .sci import units as sci_units

    try:
        result = sci_units.convert(value, src, dst)
        dimension = sci_units.dimensionality(dst)
    except formats.SciError as error:
        fail(None, "validation", str(error))
    data = {"value": value, "from": src, "to": dst, "result": result, "dimensionality": dimension}
    if current_output_mode() == "json":
        emit_json(None, "units convert", data=data)
        return
    click.echo(f"{value:g} {src} = {result:.10g} {dst}")


@units.command("check")
@click.option("--expect", "expected", multiple=True, required=True, metavar="KEY=UNIT",
              help="A metric and the unit (or any unit of the same dimension) it must be in. Repeatable.")
@click.option("--file", "metrics_file", type=click.Path(exists=True, dir_okay=False), default=None,
              help="A flat JSON object of metrics (with optional KEY__unit siblings) instead of a commit.")
@click.option("--commit", "ref", default=None, help="Commit to read metrics from (default: HEAD).")
def units_check(expected: tuple, metrics_file: str | None, ref: str | None) -> None:
    """Check that each expected metric exists, has a unit, and that unit has the expected dimension."""
    from .sci import formats
    from .sci import units as sci_units

    expect: dict[str, str] = {}
    for item in expected:
        key, sep, unit = item.partition("=")
        if not sep or not key.strip() or not unit.strip():
            fail(None, "validation", f"--expect '{item}' is not KEY=UNIT")
        expect[key.strip()] = unit.strip()
    if metrics_file:
        try:
            metrics = json.loads(Path(metrics_file).read_text(encoding="utf-8"))
        except ValueError as error:
            fail(None, "validation", f"{metrics_file} is not valid JSON: {error}")
        if not isinstance(metrics, dict):
            fail(None, "validation", f"{metrics_file} must hold a JSON object")
        source = metrics_file
    else:
        from av_engine.refs import resolve_commit

        commit = resolve_commit(ensure_repo(), ref or "HEAD")
        if commit is None:
            fail(None, "validation", f"unknown ref or commit: {ref or 'HEAD'}")
        metrics = commit.get("metrics") or {}
        source = str(commit.get("hash", ""))[:12]
    try:
        rows = sci_units.check_metrics(metrics, expect)
    except formats.SciError as error:
        fail(None, "validation", str(error))
    bad = [r for r in rows if r["status"] in ("incompatible", "no_unit", "no_metric")]
    data = {"source": source, "rows": rows, "ok": not bad}
    if bad:
        fail(None, "validation", "; ".join(f"{r['key']}: {r['status']}" for r in bad), data=data)
    if current_output_mode() == "json":
        emit_json(None, "units check", data=data)
        return
    for r in rows:
        note = f" -> {r['converted']:.6g} {r['expected']}" if r["status"] == "converted" else ""
        click.echo(f"  {r['status']:<10} {r['key']} = {r['value']} {r['unit']}{note}")

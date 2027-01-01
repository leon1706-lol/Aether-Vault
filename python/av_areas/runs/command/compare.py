"""`av compare`: runs or commits side by side. The work is in `service/reports.py`."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _emit(table: dict, command: str, fmt: str, out_path: str | None) -> None:
    from ..service.runtable import render

    if output.finish(command, table):
        return
    text = render(table, fmt)
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8", newline="\n")
        click.secho(f"Wrote {out_path}", fg="green")
    else:
        click.echo(text, nl=False)


_FORMAT = click.option("--format", "fmt", type=click.Choice(["table", "md", "csv"]), default="table", show_default=True)
_METRICS = click.option("--metrics", "metrics_csv", default=None, help="Only these metrics (comma-separated).")
_OUT = click.option("--out", "out_path", type=click.Path(dir_okay=False), default=None, help="Write the table here.")


@click.group()
def compare() -> None:
    """Compare runs or commits: one column each, metric deltas against the first."""


@compare.command("runs")
@click.argument("run_ids", nargs=-1, required=True)
@_METRICS
@_FORMAT
@_OUT
def compare_runs(run_ids: tuple, metrics_csv: str | None, fmt: str, out_path: str | None) -> None:
    """Compare RUN_IDS (sweep trials, local runs, or registry runs)."""
    table = frame.run(area.COMPARE_RUNS, contracts.CompareRuns(run_ids, metrics_csv), ensure_repo())
    _emit(table, "compare runs", fmt, out_path)


@compare.command("commits")
@click.argument("refs", nargs=-1, required=True)
@_METRICS
@_FORMAT
@_OUT
def compare_commits(refs: tuple, metrics_csv: str | None, fmt: str, out_path: str | None) -> None:
    """Compare the metrics recorded on commits (HEAD, HEAD~2, a branch or a hash prefix)."""
    table = frame.run(area.COMPARE_COMMITS, contracts.CompareCommits(refs, metrics_csv), ensure_repo())
    _emit(table, "compare commits", fmt, out_path)

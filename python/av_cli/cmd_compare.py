"""av compare (V1.8.0): metrics of several runs or commits side by side, deltas against the first."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


def _emit(table: dict, command: str, fmt: str, out_path: str | None) -> None:
    from .runtable import render

    if current_output_mode() == "json":
        emit_json(None, command, data=table)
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
    from .runtable import build_table, run_metrics

    repo_root = ensure_repo()
    columns = []
    for run_id in run_ids:
        metrics, source = run_metrics(repo_root, run_id)
        if not metrics:
            fail(None, "validation", f"no metrics found for run {run_id} (local commits, sweeps, registry)")
        columns.append({"label": run_id[:8], "metrics": metrics, "source": source})
    only = [m.strip() for m in metrics_csv.split(",") if m.strip()] if metrics_csv else None
    _emit(build_table(columns, only), "compare runs", fmt, out_path)


@compare.command("commits")
@click.argument("refs", nargs=-1, required=True)
@_METRICS
@_FORMAT
@_OUT
def compare_commits(refs: tuple, metrics_csv: str | None, fmt: str, out_path: str | None) -> None:
    """Compare the metrics recorded on commits (HEAD, HEAD~2, a branch or a hash prefix)."""
    from av_engine.refs import resolve_commit
    from .runtable import build_table

    repo_root = ensure_repo()
    columns = []
    for ref in refs:
        commit = resolve_commit(repo_root, ref)
        if commit is None:
            fail(None, "validation", f"unknown ref or commit: {ref}")
        columns.append({"label": f"{ref} ({str(commit.get('hash') or commit.get('id') or '')[:7]})".replace(" ()", ""),
                        "metrics": commit.get("metrics") or {}, "source": "commit"})
    only = [m.strip() for m in metrics_csv.split(",") if m.strip()] if metrics_csv else None
    _emit(build_table(columns, only), "compare commits", fmt, out_path)

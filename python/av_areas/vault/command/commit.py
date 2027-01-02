"""`av commit`."""
import click

from av_cli.core import compression_option, current_output_mode, emit_json, ensure_repo, fail
from av_core.errors import AVError

from .. import contracts
from ..service import commit as committing


@click.command()
@click.option("-m", "--message", required=True, help="Commit message.")
@click.option("-a", "--all", "stage_all", is_flag=True, default=False,
              help="Stage every changed or deleted tracked file first (new files still need `av add`).")
@click.option("--tag", "tags", multiple=True, help="Free-form tag label (repeatable).")
@click.option(
    "--metric",
    "metrics_raw",
    multiple=True,
    help="Metric in key=value format (repeatable). E.g. --metric sharpe=2.45",
)
@click.option("--no-upload", is_flag=True, default=False,
              help="Skip the registry entirely: persist locally and queue for `av push`.")
@compression_option
@click.option("--metric-sharpe", type=float, default=None, help="Sharpe ratio (legacy shorthand).")
@click.option("--metric-drawdown", type=float, default=None, help="Max drawdown (legacy shorthand).")
def commit(
    message: str,
    tags: tuple,
    metrics_raw: tuple,
    no_upload: bool,
    metric_sharpe: float | None,
    metric_drawdown: float | None,
    stage_all: bool,
) -> None:
    """Record staged changes to the repository with optional tags and metrics."""
    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"
    request = contracts.Commit(message, tags, metrics_raw, no_upload, metric_sharpe, metric_drawdown, stage_all)
    try:  # in text mode the commit path prints the result itself
        data = committing.commit_changes(repo_root, request, (lambda result: None) if json_mode else None)
    except AVError as exc:
        fail(None, exc.code, exc.message, command="commit", data=exc.data or None)
    if json_mode:
        emit_json(None, "commit", data=data)

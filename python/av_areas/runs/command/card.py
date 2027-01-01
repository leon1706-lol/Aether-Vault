"""av card (V1.8.0): write a model or data card for a commit."""
import os
from pathlib import Path

import click

from av_engine.treecommit import commit_scoped_paths

from av_cli.core import current_output_mode, emit_json, ensure_repo, fail


@click.group()
def card() -> None:
    """Model and data cards generated from the vault's own records."""


def _make(kind: str, ref: str, out_path: str | None, commit_it: bool, inspect: bool, max_inspect_mb: int) -> None:
    from av_engine.refs import resolve_commit

    from av_areas.runs.service.cards import build_card

    repo_root = ensure_repo()
    commit = resolve_commit(repo_root, ref)
    if commit is None:
        fail(None, "validation", f"unknown ref or commit: {ref}")
    markdown, data = build_card(repo_root, kind, commit, inspect=inspect, max_inspect_mb=max_inspect_mb)
    if commit_it and not out_path:
        out_path = f"{kind.upper()}_CARD.md"
    committed = None
    if out_path:
        target = Path(out_path)
        if not target.is_absolute():
            target = repo_root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(markdown, encoding="utf-8", newline="\n")
        data["path"] = str(target)
        if commit_it:
            try:
                rel = str(target.resolve().relative_to(repo_root.resolve())).replace(os.sep, "/")
            except ValueError:
                fail(None, "validation", "--commit needs --out inside the repository")
            committed = commit_scoped_paths(repo_root, [rel], f"{kind} card for {str(commit['hash'])[:12]}",
                                            tags=(f"card:{kind}",), result_sink=lambda _result: None)
            data["committed"] = committed
    if current_output_mode() == "json":
        data["markdown"] = markdown
        emit_json(None, f"card {kind}", data=data)
        return
    if out_path:
        click.secho(f"Wrote {data['path']}" + (f" and committed it as {committed[:7]}" if committed else ""), fg="green")
    else:
        click.echo(markdown)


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

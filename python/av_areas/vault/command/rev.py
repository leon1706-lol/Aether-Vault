"""`av show`, `av revert`, `av reset`, `av reflog`, `av ls-files`, `av ls-tree`."""
from __future__ import annotations

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


def _run(operation, request, **hooks):
    return frame.run(operation, request, repo=ensure_repo, **hooks)


@click.command("show")
@click.argument("rev", required=False, default="HEAD")
@click.option("--stat", "stat", is_flag=True, help="Only the change summary, no commit header.")
@click.option("--name-only", "name_only", is_flag=True, help="Only the names of the changed files.")
def show(rev: str, stat: bool, name_only: bool) -> None:
    """Show a commit (branch, tag, HEAD~N or hash): header, metrics, signature, and what it changed.
    An annotated tag shows its tag object first."""
    data = _run(area.SHOW_COMMIT, contracts.Rev(rev))
    if output.finish("show", data):
        return
    if name_only:
        for kind in ("added", "changed", "removed"):
            for path in data["files"].get(kind, []):
                click.echo(path)
        return
    if not stat:
        tag = data["tag"]
        if tag and tag["annotated"]:
            click.secho(f"tag {tag['name']}", fg="yellow")
            click.echo(f"Tagger: {tag['tagger']}\nDate:   {tag['time']}\n\n    {tag['message']}\n")
        click.secho(f"commit {data['hash']}", fg="yellow")
        click.echo(f"Author: {data['author']}\nDate:   {data['timestamp']}\nSignature: {data['signature']}")
        if data["run_id"]:
            click.echo(f"Run:    {data['run_id']}")
        if data["env_snapshot_id"]:
            click.echo(f"Env:    {data['env_snapshot_id']}")
        click.echo(f"\n    {data['message']}\n")
        if data["metrics"]:
            click.echo("Metrics: " + ", ".join(f"{k}={v}" for k, v in sorted(data["metrics"].items())) + "\n")
    click.echo(data["summary"])
    for kind in ("added", "changed", "removed"):
        for path in data["files"].get(kind, []):
            click.echo(f"  {kind:<8} {path}")


@click.command("revert")
@click.argument("rev")
@click.option("-m", "--message", default=None, help="Override the default 'Revert ...' message.")
@click.option("--no-commit", "no_commit", is_flag=True, help="Apply and stage the inverse change but do not commit.")
@click.option("--mainline", type=click.IntRange(min=1), default=None,
              help="For a merge commit: which parent (1-based) to revert relative to.")
def revert(rev: str, message: str | None, no_commit: bool, mainline: int | None) -> None:
    """Undo one commit by recording a NEW commit that inverts its changes (history is kept)."""
    json_mode = current_output_mode() == "json"

    def list_conflicts(refusal) -> None:
        if refusal.code == "merge_conflict" and not json_mode:
            paths = refusal.data["conflicts"]
            click.secho("Conflicting paths:\n" + "\n".join(f"  {p}" for p in paths), fg="yellow", err=True)

    # In text mode the commit reports itself, as `av commit` does.
    data = _run(area.REVERT, contracts.Revert(rev, message, no_commit, mainline), before_refusal=list_conflicts,
                result_sink=(lambda result: None) if json_mode else None)
    if json_mode:
        emit_json(None, "revert", data=data)
    elif no_commit:
        click.secho(f"Reverted {data['reverted'][:7]} in the working tree and index; run `av commit`.", fg="green")
    else:
        click.secho(f"Reverted {data['reverted'][:7]} in {str(data['commit'])[:7]}", fg="green")


@click.command("reset")
@click.argument("rev")
@click.option("--soft", "mode", flag_value="soft", help="Move the branch only; index and files keep their state.")
@click.option("--mixed", "mode", flag_value="mixed", default=True,
              help="Move the branch and reset the index to REV; files stay (default).")
@click.option("--hard", "mode", flag_value="hard", help="Also rewrite the working tree (discards changes).")
@click.option("--yes", "yes", is_flag=True, help="Allow --hard over uncommitted changes.")
def reset(rev: str, mode: str, yes: bool) -> None:
    """Move the current branch to REV. The old tip stays in `av reflog`, so a reset can be undone."""
    data = _run(area.RESET, contracts.Reset(rev, mode, yes))
    if output.finish("reset", data):
        return
    click.secho(f"{data['branch']}: {(data['from'] or '')[:7] or '(empty)'} -> {data['to'][:7]} ({mode})", fg="green")


@click.command("reflog")
@click.argument("ref", required=False, default="HEAD")
@click.option("-n", "--limit", default=30, show_default=True, help="Maximum entries.")
def reflog(ref: str, limit: int) -> None:
    """Show where HEAD (or a branch) has pointed, newest first: the way back after a reset."""
    data = _run(area.REFLOG, contracts.Reflog(ref, limit))
    if output.finish("reflog", data):
        return
    if not data["entries"]:
        click.secho("No reflog entries.", fg="yellow")
    for i, e in enumerate(data["entries"]):
        click.echo(f"{e['new'][:7]} {ref}@{{{i}}}: {e['action']}")


@click.command("ls-files")
@click.option("--staged", "staged_only", is_flag=True, help="Entries staged for the next commit.")
@click.option("--modified", "modified_only", is_flag=True, help="Tracked files changed on disk.")
@click.option("--deleted", "deleted_only", is_flag=True, help="Tracked files missing on disk.")
@click.option("--others", "others_only", is_flag=True, help="Untracked, not ignored files.")
@click.option("--ignored", "ignored_only", is_flag=True, help="Files the ignore rules hide.")
def ls_files(staged_only: bool, modified_only: bool, deleted_only: bool, others_only: bool,
             ignored_only: bool) -> None:
    """List tracked files, or only those in one state (same classification as `av status`)."""
    chosen = (("staged", staged_only), ("modified", modified_only), ("deleted", deleted_only),
              ("others", others_only), ("ignored", ignored_only))
    data = _run(area.LIST_FILES, contracts.ListFiles(next((name for name, on in chosen if on), None)))
    if output.finish("ls-files", data):
        return
    for p in data["files"]:
        click.echo(p)


@click.command("ls-tree")
@click.argument("rev", required=False, default="HEAD")
@click.argument("path", required=False, default="")
@click.option("-r", "recursive", is_flag=True, help="Recurse into directories (the tree is flat, so this lists every file under PATH).")
def ls_tree(rev: str, path: str, recursive: bool) -> None:
    """List the files recorded in a commit's tree (branch, tag, HEAD~N or hash), optionally under PATH."""
    data = _run(area.LIST_TREE, contracts.ListTree(rev, path, recursive))
    if output.finish("ls-tree", data):
        return
    for r in data["files"]:
        size = "-" if r["size"] is None else r["size"]
        click.echo(f"{(r['hash'] or '')[:7]:7} {size!s:>10}  {r['path']}{'/' if r['type'] == 'tree' else ''}")

"""`av merge`."""
import click

from av_cli import frame
from av_cli.core import compression_option, emit_json, ensure_repo, output_is_json

from .. import area, contracts


def _say_marked(result: dict) -> None:
    for path in result["marked"]:
        click.echo(f"  marked     {path}")
    for path in result["not_marked"]:
        click.echo(f"  not marked {path} (not a text file on both sides: use --resolve PATH --ours|--theirs)")
    if result["marked"]:
        click.secho("Edit the marked files, `av add` them, then `av merge --continue`.", fg="yellow")


def _explain_conflicts(data: dict) -> None:
    conflicts, ours, theirs = data["conflicts"], data["ours"], data["theirs"]
    click.secho(
        f"Merge conflicts in {data['conflict_count']} file(s) — both branches changed them "
        "differently. Resolve with:",
        fg="red",
    )
    for p in conflicts:
        click.echo(f"  {p}")
    if data["conflict_count"] > 20:
        click.echo(f"  … and {data['conflict_count'] - 20} more")
    click.secho(
        '  av merge --resolve PATH --ours|--theirs   one file at a time, then av merge --continue\n'
        '  av merge --markers           write both versions into the text files and edit them\n'
        '  av merge <target> --ours     keep this branch\'s versions\n'
        '  av merge <target> --theirs   take the target\'s versions',
        fg="yellow",
    )
    if data["ours_run_id"] or data["theirs_run_id"]:
        fmt = lambda rid: f"run:{rid[:8]}…" if rid else "(no run)"
        click.echo(f"  ours   [{ours[:7]}] belongs to {fmt(data['ours_run_id'])}")
        click.echo(f"  theirs [{theirs[:7]}] belongs to {fmt(data['theirs_run_id'])}")
    click.secho(f"  Conflict report written: {data['report_paths'][0]}", fg="cyan")
    if data.get("markers"):
        _say_marked(data["markers"])


def _explain(refusal) -> bool:
    """Says what is in the way before the exit; True when it did, so the one-line error is left out."""
    data = refusal.data or {}
    if output_is_json(click.get_current_context(silent=True)):
        return False
    if "conflict_count" in data:
        _explain_conflicts(data)
        return True
    if "dirty" in data:
        click.secho("Error: You have uncommitted changes that would be overwritten by merge:", fg="red")
        for d in data["dirty"]:
            click.echo(f"  {d}")
        click.secho("Commit them (or stash them), then merge again.", fg="yellow")
        return True
    return False


def _run(operation, request):
    """In text mode the commit path prints the merge commit itself, which `result_sink=None` asks for."""
    text = not output_is_json(click.get_current_context(silent=True))
    hooks = {"result_sink": None} if text else {}
    return frame.run(operation, request, repo=ensure_repo, command="merge", before_refusal=_explain, **hooks)


@click.command()
@compression_option
@click.argument("target", required=False)
@click.option("-m", "--message", default=None, help="Override the default merge commit message.")
@click.option("--ours", "policy_ours", is_flag=True, default=False,
              help="Resolve conflicting files by keeping THIS branch's version.")
@click.option("--theirs", "policy_theirs", is_flag=True, default=False,
              help="Resolve conflicting files by taking TARGET's version.")
@click.option("--no-ff", is_flag=True, default=False,
              help="Create a merge commit even when a fast-forward would do.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Bypass an armed branch policy (recorded in output); with --resolve, --continue or --abort, "
                   "overwrite edits that are in no commit.")
@click.option("--conflict-report", "conflict_report_path", type=click.Path(), default=None,
              help="On conflict, also write the structured conflict report to this path "
                   "(always written to .av/last_conflict.json regardless of this flag).")
@click.option("--resolve", "resolve_path", default=None, metavar="PATH",
              help="After a conflict: take one side of PATH (with --ours or --theirs).")
@click.option("--continue", "continue_merge", is_flag=True, default=False,
              help="Create the merge commit once every conflict is resolved.")
@click.option("--abort", "abort_merge", is_flag=True, default=False,
              help="Forget the conflicting merge and restore this branch's files.")
@click.option("--markers", is_flag=True, default=False,
              help="On conflict, write both versions into each conflicting text file between <<<<<<< and >>>>>>>.")
def merge(target: str | None, message: str | None, policy_ours: bool, policy_theirs: bool,
          no_ff: bool, force: bool, conflict_report_path: str | None, resolve_path: str | None,
          continue_merge: bool, abort_merge: bool, markers: bool) -> None:
    """Merge another branch or commit into the current branch. Tree-level three-way merge
    against the nearest common ancestor: per file, whichever side changed wins; if BOTH
    sides changed the same file differently, the merge aborts cleanly and lists the
    conflicts for --ours/--theirs to resolve. --markers writes both versions into the
    text files instead, to be edited, added with `av add` and finished with --continue."""
    ctx = click.get_current_context(silent=True)
    ensure_repo()
    if resolve_path or continue_merge or abort_merge or (markers and not target):
        request = contracts.MergeStep(target, message, resolve_path, continue_merge, abort_merge, policy_ours,
                                      policy_theirs, force, markers)
        _say_step(ctx, request, _run(area.MERGE_STEP, request))
        return
    data = _run(area.MERGE, contracts.Merge(target, message, policy_ours, policy_theirs, no_ff, force,
                                            conflict_report_path, markers))
    if output_is_json(ctx):
        emit_json(ctx, "merge", data=data)
        return
    if data.get("reason") == "up_to_date":
        click.secho("Already up to date.")
        return
    branch = data["branch"]
    if data["fast_forward"]:
        click.secho(f"Fast-forwarded {branch}: {data['from'][:7]} → {data['to'][:7]}", fg="green")
        return
    resolved = data["conflicts_resolved"]
    note = f", {resolved} conflict(s) auto-resolved via --{data['resolution']}" if resolved else ""
    click.secho(
        f"Merged {target} into {branch}: +{data['added']} -{data['removed']} ~{data['changed']} file(s)"
        f"{note} [{data['hash'][:7]}]",
        fg="green",
    )


def _say_step(ctx, request, data: dict) -> None:
    said_to = {key: data.pop(key) for key in ("target", "branch") if request.continue_merge and key in data}
    if output_is_json(ctx):
        emit_json(ctx, "merge", data=data)
        return
    if request.markers:
        _say_marked(data)
    elif request.abort_merge:
        click.secho(f"Merge aborted; {len(data['restored'])} file(s) restored.", fg="green")
    elif request.resolve_path:
        click.secho(f"Resolved {data['resolved']} with {data['side']}.", fg="green")
        if data["remaining"]:
            click.echo("Still conflicting: " + ", ".join(data["remaining"]))
        else:
            click.echo("Everything is resolved: `av merge --continue`.")
    else:
        click.secho(f"Merged {said_to['target']} into {said_to['branch']} [{data['hash'][:7]}]", fg="green")

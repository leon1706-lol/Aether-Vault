"""`av branch`, `av checkout`, `av switch` and `av restore`."""
import click

from av_cli import frame, output
from av_cli.core import compression_option, current_output_mode, emit_json, ensure_repo, fail

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command, before_refusal=_show_dirty)


def _show_dirty(refusal) -> bool:
    """Lists the files a switch would overwrite; True when it did, so the one-line error is left out."""
    dirty = getattr(refusal, "dirty", None)
    if not dirty or current_output_mode() == "json":
        return bool(dirty)
    command = click.get_current_context().command.name
    click.secho(f"Error: You have uncommitted changes that would be overwritten by {command}:", fg="red")
    for d in dirty[:20]:
        click.echo(f"  {d}")
    if len(dirty) > 20:
        click.echo(f"  … and {len(dirty) - 20} more")
    click.secho("Commit or `av stash` them, or re-run with --force to discard.", fg="yellow")
    return True


@click.command()
@click.argument("name", required=False)
@click.argument("target", required=False)
@click.option("--remote", "on_server", is_flag=True, help="With `delete NAME`: move the branch on the registry to the trash.")
@click.option("-d", "--delete", is_flag=True, help="Delete the local branch NAME (its commits stay).")
@click.option("--force", is_flag=True, help="With --delete: also when the current branch doesn't have its commits.")
def branch(name: str | None, target: str | None, on_server: bool, delete: bool, force: bool) -> None:
    """List branches, create one, `-d NAME` to delete one, or `delete NAME --remote`."""
    ensure_repo()
    if delete:
        if not name or target is not None or on_server:
            fail(None, "validation", "Usage: av branch -d NAME", command="branch")
        data = _run(area.DELETE_BRANCH, contracts.DeleteBranch(name, force), "branch")
        if output.finish("branch", data):
            return
        tip = data["was"]
        click.secho(f"Deleted branch '{name}'" + (f" (was {tip[:7]})" if tip else ""), fg="green")
        return
    if target is not None or on_server:
        _delete_remote_branch(name, target, on_server)
        return
    if not name:
        data = _run(area.LIST_BRANCHES, contracts.Nothing(), "branch")
        if current_output_mode() == "json":
            emit_json(None, "branch", data=data)
            return
        for br in data["branches"]:
            if br["current"]:
                click.secho(f"* {br['name']}", fg="green")
            else:
                click.echo(f"  {br['name']}")
        return
    data = _run(area.CREATE_BRANCH, contracts.OneName(name), "branch")
    if current_output_mode() == "json":
        emit_json(None, "branch", data=data)
        return
    click.secho(f"Created branch '{name}'", fg="green")


def _delete_remote_branch(action: str | None, name: str | None, on_server: bool) -> None:
    if action != "delete" or not name or not on_server:
        fail(None, "validation", "Usage: av branch delete NAME --remote (for a local branch: av branch -d NAME).",
             command="branch")
    data = _run(area.DELETE_REMOTE_BRANCH, contracts.OneName(name), "branch")
    if output.finish("branch", data):
        return
    click.echo(f"In the trash until {data['purge_at'][:10]}: `av trash restore {data['trash_id']}` brings it back.")


@click.command()
@compression_option
@click.argument("target", required=False)
@click.option("-b", "new_branch", metavar="NAME", help="Create branch NAME (at TARGET, if given) and switch to it.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
def checkout(target: str | None, new_branch: str | None, force: bool) -> None:
    """Checkout a branch or a specific commit hash."""
    if new_branch:
        _switch_new(new_branch, target, force, "checkout")
        return
    if not target:
        raise click.UsageError("Missing argument 'TARGET'.")
    _finish(_run(area.CHECKOUT, contracts.Checkout(target, force), "checkout"), "checkout", f"Checked out '{target}'")


@click.command()
@compression_option
@click.argument("name", required=False)
@click.option("-c", "--create", "new_branch", metavar="NEW",
              help="Create branch NEW and switch to it; NAME, if given, is where it starts.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
def switch(name: str | None, new_branch: str | None, force: bool) -> None:
    """Switch to the branch NAME, or create one with -c."""
    if new_branch:
        _switch_new(new_branch, name, force, "switch")
        return
    if not name:
        raise click.UsageError("Missing argument 'NAME'.")
    _finish(_run(area.SWITCH, contracts.Checkout(name, force), "switch"), "switch", f"Switched to '{name}'")


def _switch_new(name: str, start: str | None, force: bool, command: str) -> None:
    result = _run(area.NEW_BRANCH, contracts.NewBranch(name, start, force), command)
    _finish(result, command, f"Switched to a new branch '{name}'")


def _finish(result: dict, command: str, said: str) -> None:
    if output.finish(command, result):
        return
    click.secho(said, fg="green")


@click.command()
@click.option("--source", default="HEAD", show_default=True,
              help="Where to restore from: a commit hash (or unique prefix), a tag, a branch, HEAD or HEAD~1.")
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
@click.argument("paths", nargs=-1, required=True)
def restore(source: str, force: bool, paths: tuple) -> None:
    """Restore only PATHS (files or directories) from a commit.

    Unlike checkout this leaves HEAD, the index and every other file alone, so a caller can
    recover a single artifact from a dirty tree; the path reads as modified until it is added.
    Nothing is written unless every PATH is in the commit and, with no server, all its objects
    are here and intact. A missing or corrupt object fails with a non-zero exit. A file with
    changes that are in no commit is not overwritten without --force. HEAD is the commit you
    are on, HEAD~1 the one before it.
    """
    data = _run(area.RESTORE, contracts.Restore(source, paths, force), "restore")
    if output.finish("restore", data):
        return
    click.secho(f"Restored {data['count']} file(s) from {data['source'][:7]}", fg="green")

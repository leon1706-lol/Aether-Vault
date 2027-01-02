"""`av stash` and its subcommands."""
import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


def _push(message: str | None, include_untracked: bool = False) -> None:
    data = _run(area.STASH_PUSH, contracts.StashPush(message, include_untracked), "stash")
    if current_output_mode() == "json":
        emit_json(None, "stash", data=data)
        return
    if not data["stashed"]:
        click.secho("No local changes to stash", fg="yellow")
        return
    label = f": {message}" if message else ""
    click.secho(f"Saved working directory state: stash@{{0}}{label}", fg="green")


def _apply(stash_id: str | None, delete_after: bool, force: bool = False) -> None:
    command = "stash pop" if delete_after else "stash apply"
    data = _run(area.STASH_APPLY, contracts.StashApply(stash_id, delete_after, force), command)
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
        return
    if not data["applied"]:
        click.secho(f"No stash found matching '{stash_id}'" if stash_id else "No stashes to apply", fg="yellow")
        return
    verb = "Popped" if delete_after else "Applied"
    click.secho(f"{verb} stash {data['id']} ({data['restored_count']} file(s) restored)", fg="green")


@click.group(invoke_without_command=True, name="stash")
@click.option("-m", "--message", default=None, help="Optional label for this stash.")
@click.option("-u", "--include-untracked", is_flag=True, default=False, help="Also shelve untracked files.")
@click.pass_context
def stash(ctx: click.Context, message: str | None, include_untracked: bool) -> None:
    """Temporarily shelve uncommitted changes: staged, modified and deleted tracked files.

    Reverts the working tree to match HEAD, as `git stash` does, so `checkout`/`switch` can proceed
    without --force. Untracked files stay unless -u is given. `av stash pop` brings everything back.
    """
    if ctx.invoked_subcommand is None:
        _push(message, include_untracked)


@stash.command("push")
@click.option("-m", "--message", default=None, help="Optional label for this stash.")
@click.option("-u", "--include-untracked", is_flag=True, default=False, help="Also shelve untracked files.")
def stash_push_cmd(message: str | None, include_untracked: bool) -> None:
    """Shelve uncommitted changes (same as bare `av stash`)."""
    _push(message, include_untracked)


@stash.command("list")
def stash_list_cmd() -> None:
    """List stashes, newest first."""
    data = _run(area.LIST_STASHES, contracts.Nothing(), "stash list")
    if current_output_mode() == "json":
        emit_json(None, "stash list", data=data)
        return
    if not data["stashes"]:
        click.secho("No stashes", fg="yellow")
        return
    for i, one in enumerate(data["stashes"]):
        label = f": {one['message']}" if one["message"] else ""
        click.echo(f"stash@{{{i}}}  {one['created_at']}  ({one['file_count']} file(s)){label}  [{one['id']}]")


@stash.command("pop")
@click.argument("stash_id", required=False)
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
def stash_pop_cmd(stash_id: str | None, force: bool) -> None:
    """Apply the most recent (or a given) stash, then delete it."""
    _apply(stash_id, delete_after=True, force=force)


@stash.command("apply")
@click.argument("stash_id", required=False)
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
def stash_apply_cmd(stash_id: str | None, force: bool) -> None:
    """Apply the most recent (or a given) stash, keeping it for reuse."""
    _apply(stash_id, delete_after=False, force=force)


@stash.command("drop")
@click.argument("stash_id", required=False)
def stash_drop_cmd(stash_id: str | None) -> None:
    """Delete a stash without applying it."""
    data = _run(area.DROP_STASH, contracts.StashDrop(stash_id), "stash drop")
    if current_output_mode() == "json":
        emit_json(None, "stash drop", data=data)
        return
    if not data["dropped"]:
        click.secho(f"No stash found matching '{stash_id}'" if stash_id else "No stashes to drop", fg="yellow")
        return
    click.secho(f"Dropped stash {data['id']}", fg="green")

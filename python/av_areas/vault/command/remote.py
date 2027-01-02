"""av remote: named registries for a repo. `push`/`pull`/`fetch`/`clone` take `--remote NAME`."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


@click.group(invoke_without_command=True)
@click.pass_context
def remote(ctx) -> None:
    """Manage named registries (origin is the repo's own)."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(remote_list)


@remote.command("list")
def remote_list() -> None:
    """List remotes (origin first)."""
    data = _run(area.LIST_REMOTES, contracts.Nothing(), "remote list")
    if output.finish("remote list", data):
        return
    for row in data["remotes"]:
        click.echo(f"{row['name']}\t{row['url']}")


@remote.command("add")
@click.argument("name")
@click.argument("url")
def remote_add(name: str, url: str) -> None:
    """Add a remote NAME at URL."""
    data = _run(area.ADD_REMOTE, contracts.AddRemote(name, url), "remote add")
    if output.finish("remote add", data):
        return
    click.secho(f"Added remote '{name}'", fg="green")


@remote.command("remove")
@click.argument("name")
def remote_remove(name: str) -> None:
    """Remove remote NAME (origin cannot be removed)."""
    data = _run(area.REMOVE_REMOTE, contracts.OneName(name), "remote remove")
    if output.finish("remote remove", data):
        return
    click.secho(f"Removed remote '{name}'", fg="green")


@remote.command("rename")
@click.argument("old")
@click.argument("new")
def remote_rename(old: str, new: str) -> None:
    """Rename remote OLD to NEW."""
    data = _run(area.RENAME_REMOTE, contracts.RenameRemote(old, new), "remote rename")
    if output.finish("remote rename", data):
        return
    click.secho(f"Renamed remote '{old}' to '{new}'", fg="green")


@remote.command("set-url")
@click.argument("name")
@click.argument("url")
@click.option("--allow-insecure-auth", is_flag=True,
              help="Send your access token to this remote even over plain http (a trusted network only).")
def remote_set_url(name: str, url: str, allow_insecure_auth: bool) -> None:
    """Point remote NAME at URL (origin updates the repo's own remote_url)."""
    data = _run(area.SET_REMOTE_URL, contracts.SetRemoteUrl(name, url, allow_insecure_auth), "remote set-url")
    if allow_insecure_auth and current_output_mode() != "json":
        click.secho("Anyone on the network between you and this remote can read the token.", fg="yellow")
    if output.finish("remote set-url", data):
        return
    click.secho(f"Remote '{name}' now points at {data['url']}", fg="green")


@remote.command("show")
@click.argument("name")
def remote_show(name: str) -> None:
    """Show remote NAME and whether its registry answers."""
    data = _run(area.SHOW_REMOTE, contracts.OneName(name), "remote show")
    if output.finish("remote show", data):
        return
    click.echo(f"* remote {name}\n  URL: {data['url']}\n  reachable: {'yes' if data['reachable'] else 'no'}\n"
               f"  pending push: {data['pending_push']}")

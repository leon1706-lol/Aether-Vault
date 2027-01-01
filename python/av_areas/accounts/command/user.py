"""av user — DB-backed user administration, remote over HTTP like `av token`.

Local provisioning (`av user create`) is the manual counterpart to provisioning through SSO sign-in or SCIM — for
operators who want to create accounts by hand rather than through an identity provider.
"""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request, command: str):
    return frame.run(operation, request, command=command, repo=ensure_repo)


@click.group()
def user() -> None:
    """Manage users on the configured registry's tenant (remote-administrable)."""


@user.command(name="create")
@click.argument("username")
@click.option("--email", default=None)
@click.option("--display-name", "display_name", default=None)
def user_create(username: str, email: str | None, display_name: str | None) -> None:
    """Provision a local user (source='local')."""
    result = _run(area.CREATE_USER, contracts.CreateUser(username, email, display_name), "user create")
    if output.finish("user create", result):
        return
    verb = "Created" if result["status"] == "created" else "Already exists"
    click.secho(f"{verb}: {username} ({result['id']})", fg="green")


@user.command(name="list")
def user_list() -> None:
    """List users on your tenant."""
    data = _run(area.LIST_USERS, contracts.Nothing(), "user list")
    if output.finish("user list", data):
        return
    if not data["users"]:
        click.secho("No users on this tenant.", fg="yellow")
        return
    for u in data["users"]:
        status_color = "green" if u["status"] == "active" else "red"
        click.secho(f"  {u['id']}  {u['username']}  [{u['status']}]  source={u['source']}",
                   fg=status_color)


@user.command(name="suspend")
@click.argument("user_id")
def user_suspend(user_id: str) -> None:
    """Suspend a user and immediately revoke every live session/token they hold."""
    data = _run(area.SUSPEND_USER, contracts.OneId(user_id), "user suspend")
    if output.finish("user suspend", data):
        return
    click.secho(f"User '{user_id}' suspended — all sessions/tokens revoked.", fg="green")


@user.command(name="show")
@click.argument("user_id")
def user_show(user_id: str) -> None:
    """Show one user of your tenant."""
    result = _run(area.SHOW_USER, contracts.OneId(user_id), "user show")
    if output.finish("user show", result):
        return
    for key, value in result.items():
        click.echo(f"  {key}: {value}")


@user.command(name="delete")
@click.argument("user_id")
def user_delete(user_id: str) -> None:
    """Delete a user: revokes their sessions/tokens and frees the username (audit history stays)."""
    result = _run(area.DELETE_USER, contracts.OneId(user_id), "user delete")
    if output.finish("user delete", result):
        return
    click.secho(f"User '{user_id}' deleted.", fg="green")

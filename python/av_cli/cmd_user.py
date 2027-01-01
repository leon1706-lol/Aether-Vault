"""av user — DB-backed user administration (v1.3.2), remote over HTTP like `av token`.

Local provisioning (`av user create`) is the manual counterpart to JIT provisioning via
SSO login or SCIM `POST /scim/v2/Users` — for operators who want to create accounts by
hand rather than through an IdP.
"""

import click

from .core import ensure_repo
from . import online
from . import output


@click.group()
def user() -> None:
    """Manage users on the configured registry's tenant (remote-administrable)."""


@user.command(name="create")
@click.argument("username")
@click.option("--email", default=None)
@click.option("--display-name", "display_name", default=None)
def user_create(username: str, email: str | None, display_name: str | None) -> None:
    """Provision a local user (source='local')."""
    repo_root = ensure_repo()
    client = online.registry(repo_root)
    body = {"username": username}
    if email:
        body["email"] = email
    if display_name:
        body["display_name"] = display_name
    result = online.call(client, "post", "/api/users", json=body,
        offline="Registry unreachable — no user was created.", failed="User creation failed",
        errors={401: ("auth_failed", "Registry rejected the request (401)."), 403: ("scope_denied", "Your token lacks the user:write scope.")},
        command="user create")
    if output.finish("user create", result):
        return
    verb = "Created" if result["status"] == "created" else "Already exists"
    click.secho(f"{verb}: {username} ({result['id']})", fg="green")


@user.command(name="list")
def user_list() -> None:
    """List users on your tenant."""
    repo_root = ensure_repo()
    client = online.registry(repo_root)
    answer = online.call(client, "get", "/api/users", offline="Registry unreachable — user list not readable.",
        failed="List failed", command="user list")
    users = answer.get("users", [])
    if output.finish("user list", {"users": users}):
        return
    if not users:
        click.secho("No users on this tenant.", fg="yellow")
        return
    for u in users:
        status_color = "green" if u["status"] == "active" else "red"
        click.secho(f"  {u['id']}  {u['username']}  [{u['status']}]  source={u['source']}",
                   fg=status_color)


@user.command(name="suspend")
@click.argument("user_id")
def user_suspend(user_id: str) -> None:
    """Suspend a user and immediately revoke every live session/token they hold."""
    repo_root = ensure_repo()
    client = online.registry(repo_root)
    online.call(client, "post", f"/api/users/{user_id}/suspend", offline="Registry unreachable — user not suspended.",
        failed="Suspend failed", errors={404: ("validation", f"No such user '{user_id}' on your tenant.")},
        command="user suspend")
    if output.finish("user suspend", {"id": user_id, "suspended": True}):
        return
    click.secho(f"User '{user_id}' suspended — all sessions/tokens revoked.", fg="green")


@user.command(name="show")
@click.argument("user_id")
def user_show(user_id: str) -> None:
    """Show one user of your tenant."""
    from .admin_http import call

    result = call(ensure_repo(), "user show", "GET", f"/api/users/{user_id}", missing=f"No such user '{user_id}'.")
    if output.finish("user show", result):
        return
    for key, value in result.items():
        click.echo(f"  {key}: {value}")


@user.command(name="delete")
@click.argument("user_id")
def user_delete(user_id: str) -> None:
    """Delete a user: revokes their sessions/tokens and frees the username (audit history stays)."""
    from .admin_http import call

    result = call(ensure_repo(), "user delete", "DELETE", f"/api/users/{user_id}", missing=f"No such user '{user_id}'.")
    if output.finish("user delete", result):
        return
    click.secho(f"User '{user_id}' deleted.", fg="green")

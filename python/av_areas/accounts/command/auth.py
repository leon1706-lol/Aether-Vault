"""Protected-mode token management (auth group)."""
import click

from av_cli import frame, output
from av_cli.core import EditionGroup, current_output_mode, emit_json, ensure_repo, fail
from av_cli.deprecated import deprecated_alias
from av_cli.local_server import LocalServer
from av_cli.local_server import _restart_server_for_token_change  # noqa: F401 - the name of 1.16
from av_cli.local_server import generate_and_apply_token as _generate_and_apply_token  # noqa: F401 - the name of 1.16

from .. import area, contracts
from ..service import protected


def _run(operation, request, command: str):
    try:
        return frame.run(operation, request, command=command, repo=ensure_repo, server=LocalServer())
    except protected.UsersFileError as problem:
        raise click.ClickException(str(problem)) from None


@click.group(cls=EditionGroup)
def auth() -> None:
    """Manage the optional access-token gate ("Protected" mode). Unset/empty (the default)
    means "Anonymous" — no credentials needed; setting a token switches every route
    (reads included) to require it. The owner uses a shared secret (`set-token`);
    teammates get their own revocable tokens via `add-user`."""


@auth.command(name="set-token")
@click.argument("token", required=False, default=None)
def auth_set_token(token: str | None) -> None:
    """Set (or rotate) the access token, generating one if TOKEN is omitted. There's no
    password-reset flow since this is a shared secret, not a real account -- re-running
    this command IS the recovery path."""
    data = _run(area.SET_TOKEN, contracts.SetToken(token), "auth set-token")
    if output.finish("auth set-token", data):
        return
    click.secho(f"Token set: {data['token']}", fg="green")
    click.secho("Save this — it won't be shown again. Share it with teammates who need access.", fg="yellow")


@auth.command(name="clear")
def auth_clear() -> None:
    """Remove the access token everywhere — back to "Anonymous" mode."""
    data = _run(area.CLEAR_TOKEN, contracts.Nothing(), "auth clear")
    if output.finish("auth clear", data):
        return
    click.secho("Token cleared — this registry is now Anonymous (no token required).", fg="green")


@auth.command(name="doctor")
def auth_doctor() -> None:
    """Diagnose Protected-mode onboarding: token configured, server reachable, token
    actually authenticates, AV_AUTH_USERS parses. Read-only; each check reports pass/fail
    plus the exact fix command."""
    data = _run(area.CHECK_PROTECTION, contracts.Nothing(), "auth doctor")
    if current_output_mode() == "json":
        emit_json(None, "auth doctor", data=data)
        return
    for c in data["checks"]:
        label = "[OK]  " if c["ok"] else "[FAIL]"
        color = "green" if c["ok"] else "red"
        click.secho(f"{label} {c['name']}: {c['detail']}", fg=color)
        if not c["ok"] and c["fix"]:
            click.secho(f"       fix: {c['fix']}", fg="yellow")
    click.echo("")
    click.secho("Healthy." if data["healthy"] else "Problems found — see fixes above.",
                fg="green" if data["healthy"] else "red", bold=True)


@auth.command(name="rotate")
@click.option("--user", "username", default=None,
              help="Rotate this user's personal token instead of the owner shared secret.")
def auth_rotate(username: str | None) -> None:
    """Mint a fresh token, invalidating the old one immediately. Prints the new value once."""
    data = _run(area.ROTATE_TOKEN, contracts.RotateToken(username), "auth rotate")
    json_mode = current_output_mode() == "json"
    if data["token"] is None:
        if json_mode:
            fail(None, "validation", f"No such user '{username}'.", command="auth rotate")
        click.secho(f"No such user '{username}' — use `av auth add-user` first.", fg="red")
        return
    if json_mode:
        emit_json(None, "auth rotate", data=data)
        return
    label = f"{username}'s" if username else "the"
    click.secho(f"Rotated {label} token: {data['token']}", fg="green")
    click.secho("Save this — it won't be shown again. The old token stopped working immediately.",
                fg="yellow")


@auth.command(name="status")
def auth_status() -> None:
    """Report whether an access token is currently configured, without printing it."""
    data = _run(area.TOKEN_STATE, contracts.Nothing(), "auth status")
    if current_output_mode() == "json":
        emit_json(None, "auth status", data=data)
        return
    if not data["configured"]:
        click.secho("Anonymous — no token configured for this repo.", fg="yellow")
        return
    click.secho(f"Protected — token configured for this repo: {data['masked_token']}", fg="green")


# ---------------------------------------------------------------------------
# Per-user access tokens (AV_AUTH_USERS JSON map in .env)
# ---------------------------------------------------------------------------

@auth.command(name="add-user")
@click.argument("name")
@click.argument("token", required=False, default=None)
@click.option("--expires-in-days", "expires_in_days", type=int, default=None,
              help="Optional: this user's token stops authenticating after N days "
                   "(default: never expires).")
@click.option("--scope", "scopes", multiple=True,
              help="v1.3.1: restrict this token to specific permissions (repeatable), "
                   "e.g. --scope eval:write --scope review. Omit for an unrestricted "
                   "token (the default — matches every pre-v1.3.1 user). Enforced "
                   "server-side (server.py::require_scope) on routes that declare one;"
                   " see docs/agents/rsi-operator-guide.md for the scope vocabulary.")
def auth_add_user(name: str, token: str | None, expires_in_days: int | None,
                   scopes: tuple[str, ...]) -> None:
    """Grant NAME its own access token (generating one if TOKEN is omitted). Per-user
    tokens work alongside the owner's shared secret; the token prints once."""
    data = _run(area.ADD_TOKEN_USER, contracts.AddTokenUser(name, token, expires_in_days, scopes), "auth add-user")
    if output.finish("auth add-user", data):
        return
    if not data["added"]:
        click.secho(
            f"User '{name}' already exists — revoke with `av auth remove-user {name}` "
            "and re-add to rotate.",
            fg="yellow",
        )
        return
    click.secho(f"User '{name}' added. Token: {data['token']}", fg="green")
    if data["expires_at"]:
        click.secho(f"Expires: {data['expires_at']}", fg="cyan")
    if data["scopes"]:
        click.secho(f"Scopes: {', '.join(data['scopes'])}", fg="cyan")
    click.secho(
        "Share it with them — they enable it via `av auth set-token <token>` in their repo.",
        fg="yellow",
    )


@auth.command(name="list-users")
def auth_list_users() -> None:
    """List per-user access tokens (masked, never printed in full)."""
    data = _run(area.LIST_TOKEN_USERS, contracts.Nothing(), "auth list-users")
    if output.finish("auth list-users", data):
        return
    if not data["users"]:
        click.secho("No per-user tokens configured (the owner shared secret may still apply).", fg="yellow")
        return
    for user in data["users"]:
        expiry_suffix = f"  (expires {user['expires_at']})" if user["expires_at"] else ""
        scope_suffix = f"  [scopes: {', '.join(user['scopes'])}]" if user["scopes"] else ""
        click.echo(f"  {user['name']}: {user['masked_token']}{expiry_suffix}{scope_suffix}")


@auth.command(name="remove-user")
@click.argument("name")
def auth_remove_user(name: str) -> None:
    """Revoke NAME's personal access token."""
    data = _run(area.REMOVE_TOKEN_USER, contracts.OneName(name), "auth remove-user")
    if output.finish("auth remove-user", data):
        return
    if not data["removed"]:
        click.secho(f"No such user '{name}'.", fg="yellow")
        return
    click.secho(f"User '{name}' revoked.", fg="green")


# Deprecated top-level spellings (removal: v2.0.0, development/deprecations.yml). Copies, so the note shows only for
# them, never for `av auth add-user`.
add_user_alias = deprecated_alias(auth_add_user, "av auth add-user")
list_users_alias = deprecated_alias(auth_list_users, "av auth list-users")
remove_user_alias = deprecated_alias(auth_remove_user, "av auth remove-user")

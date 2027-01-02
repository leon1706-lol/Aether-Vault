"""av login/logout/whoami — SSO device-code login for the CLI. Drives the OAuth2 device-code flow (print a URL and a
short code, poll until the user approves in their browser) since a redirect is the wrong UX for a terminal. The
session is stored via `session_store.py` and picked up by every other command through `resolve_remote()` — a third
credential path beside `av auth *` and `av token *`.
"""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, find_repo_root
from av_engine import account_api

from .. import area, contracts


def _announce_sso(address: str, code: str) -> None:
    # In JSON mode nothing may precede the envelope; the address and code are inside it.
    if current_output_mode() == "json":
        return
    click.secho(f"To log in, open this URL in your browser:\n\n  {address}\n", fg="cyan")
    click.secho(f"User code: {code}", fg="cyan")


def _forget_driver_rights() -> None:
    from av_cli.driver_frame import forget_cached_rights

    forget_cached_rights()


@click.command(name="login")
@click.option("--provider", "provider_id", default=None,
              help="SSO provider id (see `av idp list`). Required when the server has "
                   "more than one configured provider.")
@click.option("--url", "url_opt", default=None,
              help="Registry URL. Defaults to this repo's configured remote if run "
                   "inside one, else http://localhost:8000.")
@click.option("--no-browser", is_flag=True,
              help="Don't try to open the login URL automatically -- just print it.")
def login(provider_id: str | None, url_opt: str | None, no_browser: bool) -> None:
    """Log in via SSO and store a session for this machine (`av logout` clears it)."""
    data = frame.run(area.LOGIN, contracts.Login(url_opt, provider_id, not no_browser), command="login",
                     repo=find_repo_root, announce_sso=_announce_sso,
                     announce=None if current_output_mode() == "json" else account_api.show_code)
    if output.finish("login", data):
        return
    who = data.get("account") or data.get("username", "(unknown)")
    click.secho(f"Logged in as {who} on {data['url']}.", fg="green")


@click.command(name="logout")
def logout() -> None:
    """Clear the locally stored SSO session (does not revoke it server-side -- use
    `av token revoke` for a static token, or ask an admin to revoke your session row)."""
    data = frame.run(area.LOGOUT, contracts.Nothing(), command="logout", signed_out=_forget_driver_rights)
    if output.finish("logout", data):
        return
    click.secho("Logged out.", fg="green")


@click.command(name="whoami")
def whoami() -> None:
    """Show the identity the currently configured registry resolves you as."""
    seen: dict = {}
    result = frame.run(area.WHOAMI, contracts.Nothing(), command="whoami", repo=find_repo_root,
                       seen=lambda url: seen.update(url=url))
    if output.finish("whoami", result):
        return
    click.echo(f"  registry:    {seen['url']}")
    click.echo(f"  username:    {result['username']}")
    click.echo(f"  auth method: {result['auth_method']}")
    click.echo(f"  tenant:      {result.get('tenant_id') or '(none -- anonymous)'}")
    if result.get("role_names"):
        click.echo(f"  roles:       {', '.join(result['role_names'])}")
    click.echo(f"  scopes:      {', '.join(result.get('scopes') or [])}")

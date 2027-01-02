"""av account — several accounts on one computer, each with its own sign-in, PIN lock and "stay signed in"."""
import os
import sys

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail, find_repo_root
from av_engine import account_api, accounts_store

from .. import area, contracts


def _secret(env: str, prompt: str, confirm: bool = False) -> str:
    """From the environment or a hidden prompt: a secret never appears among the arguments."""
    value = os.environ.get(env)
    if value:
        return value
    if current_output_mode() == "json" or not sys.stdin.isatty():
        fail(None, "validation", f"Set {env} to pass this without a prompt.", command="account")
    return click.prompt(prompt, hide_input=True, confirmation_prompt=confirm)


def _forget_driver_rights() -> None:
    from av_cli.driver_frame import forget_cached_rights

    forget_cached_rights()


@click.group(name="account")
def account() -> None:
    """Accounts on this computer."""


@account.command(name="list")
def list_cmd() -> None:
    """Show every account and which one is active."""
    data = frame.run(area.LIST_ACCOUNTS, contracts.Nothing(), command="account list")
    rows = data["accounts"]
    if output.finish("account list", data):
        return
    if not rows:
        click.echo("No accounts yet: `av account create NAME` (this computer only) or `av account add --url URL`.")
    for row in rows:
        marks = [m for m, on in (("locked", row["locked"]), ("PIN", row["pin"]), ("signed out", row["kind"] == "server" and not row["signed_in"])) if on]
        click.echo(f"{'*' if row['active'] else ' '} {row['name']}  {row['url'] or '(local)'}  {', '.join(marks)}")


@account.command(name="create")
@click.argument("name")
def create(name: str) -> None:
    """A private account that lives only on this computer (no server, no email)."""
    data = frame.run(area.CREATE_ACCOUNT, contracts.OneName(name), command="account create")
    output.finish("account create", data, f"Account '{name}' created. Set a PIN with `av account pin {name}`.", fg="green")


@account.command(name="add")
@click.argument("name", required=False)
@click.option("--url", required=True, help="The server to sign in to.")
@click.option("--login", "login_name", default=None, help="Email or name; with it the password is asked here instead of in the browser.")
@click.option("--token", "use_token", is_flag=True, help="Store a registry access token (AV_TOKEN or a prompt) instead of signing in.")
@click.option("--no-browser", is_flag=True, help="Print the sign-in page instead of opening it.")
def add(name: str, url: str, login_name: str, use_token: bool, no_browser: bool) -> None:
    """Sign in to a server and remember the account."""
    if use_token:
        if not name:
            fail(None, "validation", "Give the account a name.", command="account add")
        request = contracts.AddAccount(url=url, name=name, token=_secret("AV_TOKEN", "Access token"))
    elif login_name:
        request = contracts.AddAccount(url=url, name=name, login_name=login_name,
                                       password=_secret("AV_PASSWORD", "Password"), totp=os.environ.get("AV_TOTP"))
    else:
        request = contracts.AddAccount(url=url, name=name, open_browser=not no_browser)
    data = frame.run(area.ADD_ACCOUNT, request, command="account add",
                     announce=None if current_output_mode() == "json" else account_api.show_code)
    output.finish("account add", data, f"Signed in as '{data['name']}' on {data['url']}.", fg="green")


@account.command(name="use")
@click.argument("name")
@click.option("--here", is_flag=True, help="Use this account for this repository only.")
def use(name: str, here: bool) -> None:
    """Make NAME the active account."""
    data = frame.run(area.USE_ACCOUNT, contracts.UseAccount(name, here), command="account use", repo=find_repo_root)
    output.finish("account use", data, f"Using '{name}'{' in this repository' if here else ''}.", fg="green")


@account.command(name="remove")
@click.argument("name")
def remove(name: str) -> None:
    """Sign out and forget an account. Local repositories are not touched."""
    data = frame.run(area.REMOVE_ACCOUNT, contracts.OneName(name), command="account remove",
                     signed_out=_forget_driver_rights)
    output.finish("account remove", data, f"Removed '{data['name']}'.", fg="green")


@account.command(name="lock")
@click.argument("name", required=False)
def lock(name: str) -> None:
    """Block online access until the PIN is entered. Commits keep saving locally."""
    data = frame.run(area.LOCK_ACCOUNT, contracts.MaybeName(name), command="account lock",
                     signed_out=_forget_driver_rights)
    output.finish("account lock", data, f"'{data['name']}' is locked.", fg="green")


@account.command(name="unlock")
@click.argument("name", required=False)
def unlock(name: str) -> None:
    """Unlock with the PIN (AV_PIN or a prompt). With "always ask" this lasts 15 minutes."""
    data = frame.run(area.UNLOCK_ACCOUNT, contracts.Unlock(name, _secret("AV_PIN", "PIN")), command="account unlock")
    output.finish("account unlock", data, f"'{data['name']}' is unlocked.", fg="green")


@account.command(name="pin")
@click.argument("name", required=False)
def pin(name: str) -> None:
    """Set or change the four-digit PIN (AV_PIN, and AV_OLD_PIN when changing)."""
    name, entry = accounts_store.get(accounts_store.load(), name)
    old = _secret("AV_OLD_PIN", "Current PIN") if entry.get("pin") else None
    data = frame.run(area.SET_PIN, contracts.SetPin(name, _secret("AV_PIN", "New PIN", confirm=True), old),
                     command="account pin")
    output.finish("account pin", data, f"PIN set for '{name}'. It guards against casual use, not against someone who copies your files.", fg="green")


@account.command(name="stay-signed-in")
@click.argument("state", type=click.Choice(["on", "off"]))
@click.argument("name", required=False)
def stay_signed_in(state: str, name: str) -> None:
    """"on": stay signed in on this computer. "off": always ask for the PIN. Needs a PIN."""
    name, _ = accounts_store.get(accounts_store.load(), name)
    data = frame.run(area.STAY_SIGNED_IN, contracts.StaySignedIn(name, state == "on", _secret("AV_PIN", "PIN")),
                     command="account stay-signed-in")
    output.finish("account stay-signed-in", data, f"'{name}' {'stays signed in' if state == 'on' else 'will ask for the PIN'}.", fg="green")

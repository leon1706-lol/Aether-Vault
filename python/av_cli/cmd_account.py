"""av account — several accounts on one computer, each with its own sign-in, PIN lock and "stay signed in"."""
import os
import sys

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail, find_repo_root, load_config, save_config
from av_engine import accounts_store
from . import account_api


def _done(command: str, data: dict, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.secho(text, fg="green")


def _secret(env: str, prompt: str, confirm: bool = False) -> str:
    """From the environment or a hidden prompt: a secret never appears among the arguments."""
    value = os.environ.get(env)
    if value:
        return value
    if current_output_mode() == "json" or not sys.stdin.isatty():
        fail(None, "validation", f"Set {env} to pass this without a prompt.", command="account")
    return click.prompt(prompt, hide_input=True, confirmation_prompt=confirm)


@click.group(name="account")
def account() -> None:
    """Accounts on this computer."""


@account.command(name="list")
def list_cmd() -> None:
    """Show every account and which one is active."""
    rows = accounts_store.describe()
    if current_output_mode() == "json":
        emit_json(None, "account list", data={"accounts": rows})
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
    accounts_store.add(name, "private")
    _done("account create", {"name": name}, f"Account '{name}' created. Set a PIN with `av account pin {name}`.")


@account.command(name="add")
@click.argument("name", required=False)
@click.option("--url", required=True, help="The server to sign in to.")
@click.option("--login", "login_name", default=None, help="Email or name; with it the password is asked here instead of in the browser.")
@click.option("--token", "use_token", is_flag=True, help="Store a registry access token (AV_TOKEN or a prompt) instead of signing in.")
@click.option("--no-browser", is_flag=True, help="Print the sign-in page instead of opening it.")
def add(name: str, url: str, login_name: str, use_token: bool, no_browser: bool) -> None:
    """Sign in to a server and remember the account."""
    url = url.rstrip("/")
    if use_token:
        if not name:
            fail(None, "validation", "Give the account a name.", command="account add")
        accounts_store.add(name, "server", url, tokens={"access": _secret("AV_TOKEN", "Access token")})
    elif login_name:
        body = {"login": login_name, "password": _secret("AV_PASSWORD", "Password")}
        if os.environ.get("AV_TOTP"):
            body["totp"] = os.environ["AV_TOTP"]
        tokens = account_api.call(url, "POST", "/api/account/login", json_body=body, command="account add")
        name, _ = account_api.store_sign_in(url, tokens, name)
    else:
        tokens = account_api.device_sign_in(url, open_browser=not no_browser, command="account add")
        name, _ = account_api.store_sign_in(url, tokens, name)
    _done("account add", {"name": name, "url": url}, f"Signed in as '{name}' on {url}.")


@account.command(name="use")
@click.argument("name")
@click.option("--here", is_flag=True, help="Use this account for this repository only.")
def use(name: str, here: bool) -> None:
    """Make NAME the active account."""
    accounts_store.get(accounts_store.load(), name)
    if here:
        repo_root = find_repo_root()
        if repo_root is None:
            fail(None, "not_a_repo", "Run this inside a repository.", command="account use")
        cfg = load_config(repo_root)
        cfg["account"] = name
        save_config(repo_root, cfg)
    else:
        accounts_store.use(name)
    _done("account use", {"name": name, "here": here}, f"Using '{name}'{' in this repository' if here else ''}.")


@account.command(name="remove")
@click.argument("name")
def remove(name: str) -> None:
    """Sign out and forget an account. Local repositories are not touched."""
    data = accounts_store.load()
    name, entry = accounts_store.get(data, name)
    if entry["kind"] == "server" and not accounts_store.is_locked(name, entry):
        try:
            import requests

            from av_engine import transport

            token = accounts_store.credential_for(entry["url"], name)
            if token and not transport.refusal(entry["url"]):
                requests.post(f"{entry['url']}/api/account/logout", headers={"Authorization": f"Bearer {token}"}, timeout=10)
        except Exception:
            pass  # offline: the session ends on its own
    accounts_store.remove(name)
    _forget_driver_rights()
    _done("account remove", {"name": name}, f"Removed '{name}'.")


@account.command(name="lock")
@click.argument("name", required=False)
def lock(name: str) -> None:
    """Block online access until the PIN is entered. Commits keep saving locally."""
    name = accounts_store.lock(name)
    _forget_driver_rights()
    _done("account lock", {"name": name}, f"'{name}' is locked.")


def _forget_driver_rights() -> None:
    from .cmd_driver import forget_cached_rights

    forget_cached_rights()


@account.command(name="unlock")
@click.argument("name", required=False)
def unlock(name: str) -> None:
    """Unlock with the PIN (AV_PIN or a prompt). With "always ask" this lasts 15 minutes."""
    name = accounts_store.unlock(name, _secret("AV_PIN", "PIN"))
    _done("account unlock", {"name": name}, f"'{name}' is unlocked.")


@account.command(name="pin")
@click.argument("name", required=False)
def pin(name: str) -> None:
    """Set or change the four-digit PIN (AV_PIN, and AV_OLD_PIN when changing)."""
    data = accounts_store.load()
    name, entry = accounts_store.get(data, name)
    old = _secret("AV_OLD_PIN", "Current PIN") if entry.get("pin") else None
    accounts_store.set_pin(name, _secret("AV_PIN", "New PIN", confirm=True), old)
    _done("account pin", {"name": name}, f"PIN set for '{name}'. It guards against casual use, not against someone who copies your files.")


@account.command(name="stay-signed-in")
@click.argument("state", type=click.Choice(["on", "off"]))
@click.argument("name", required=False)
def stay_signed_in(state: str, name: str) -> None:
    """"on": stay signed in on this computer. "off": always ask for the PIN. Needs a PIN."""
    name, _ = accounts_store.get(accounts_store.load(), name)
    accounts_store.set_stay_signed_in(name, state == "on", _secret("AV_PIN", "PIN"))
    _done("account stay-signed-in", {"name": name, "stay_signed_in": state == "on"},
          f"'{name}' {'stays signed in' if state == 'on' else 'will ask for the PIN'}.")

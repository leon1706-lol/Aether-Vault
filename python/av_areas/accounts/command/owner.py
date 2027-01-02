"""av owner — the admin key, staff roles and license signing: what only the owner of Aether-Vault does."""
import os
import sys
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, fail
from av_core import license_check

from .. import area, contracts
from ..service import owner as owner_service
from ..service import owner_key

_PLANS = ("pro", "team", "enterprise", "enterprise_plus")


@click.group(name="owner")
def owner() -> None:
    """The owner's tools."""


@owner.command(name="license-keygen")
def license_keygen() -> None:
    """Make a signing key. The private half stays in your home folder; the public half ships with the package."""
    data = frame.run(area.KEYGEN_LICENSE, contracts.Nothing(), command="owner license-keygen")
    output.finish("owner license-keygen", data, f"Signing key {data['key_id']} created.\nBack up {data['private_key']} now: without it no new license can be made.\n"
          f"Commit {license_check.KEYS_PATH.name} so that others accept the keys you sign.", fg="green")


@owner.group(name="license")
def license_() -> None:
    """Issue, list and revoke license keys."""


@license_.command(name="issue")
@click.option("--firm", required=True, help="Who the license is for.")
@click.option("--plan", type=click.Choice(_PLANS), default="team")
@click.option("--users", type=click.IntRange(min=1), default=5)
@click.option("--days", type=click.IntRange(min=1, max=365), default=365)
@click.option("--device", default=None, metavar="HASH", help="Bind to one computer (`av device id`).")
@click.option("--trial", is_flag=True, help="A 14-day key for one computer.")
def issue(firm: str, plan: str, users: int, days: int, device: str | None, trial: bool) -> None:
    """Sign a new license key."""
    data = frame.run(area.ISSUE_LICENSE, contracts.IssueLicense(firm, plan, users, days, device, trial),
                     command="owner license issue")
    output.finish("owner license issue", data, f"{data['license_id']} until {data['ends'][:10]}:\n{data['key']}", fg="green")


@license_.command(name="list")
def list_cmd() -> None:
    """Every license issued from this computer."""
    data = frame.run(area.LIST_LICENSES, contracts.Nothing(), command="owner license list")
    if output.finish("owner license list", data):
        return
    for row in data["licenses"]:
        click.echo(f"{row['license_id']}  {row['firm']}  {row['plan']}  until {row['ends'][:10]}"
                   + ("  REVOKED" if row["revoked"] else ""))
    if not data["licenses"]:
        click.echo("No licenses issued yet.")


@license_.command(name="revoke")
@click.argument("license_id")
def revoke(license_id: str) -> None:
    """Mark a key revoked, here and on the server you are signed in to as an admin."""
    data = frame.run(area.REVOKE_LICENSE, contracts.OneLicense(license_id), command="owner license revoke")
    output.finish("owner license revoke", data, f"Revoked {license_id}" + (" on the server too." if data["server"] else " in your list only."), fg="green")


# ---------------------------------------------------------------------------
# The admin key
# ---------------------------------------------------------------------------

_CONTAINER = "aether-vault-engine"


def _new_key(own: bool, command: str) -> str:
    """A random key, or the owner's own (AV_OWNER_NEW_KEY or a hidden prompt)."""
    if not own:
        return owner_key.random_key()
    key = os.environ.get("AV_OWNER_NEW_KEY")
    if not key:
        if current_output_mode() == "json" or not sys.stdin.isatty():
            fail(None, "validation", "Set AV_OWNER_NEW_KEY to pass your own key.", command=command)
        key = click.prompt("Your key", hide_input=True, confirmation_prompt=True)
    if len(key) < owner_key.MIN_LENGTH:
        fail(None, "validation", f"A key has at least {owner_key.MIN_LENGTH} characters.", command=command)
    if owner_key.is_weak(key) and current_output_mode() != "json":
        click.secho("Warning: this key is easy to guess.", fg="yellow", err=True)
    return key


def _ask(env: str, prompt: str) -> str:
    value = os.environ.get(env)
    if value:
        return value
    if current_output_mode() == "json" or not sys.stdin.isatty():
        return ""
    return click.prompt(prompt, hide_input=True)


def _mailed_code() -> str:
    return _ask("AV_OWNER_CODE", "This computer is new. Code from your mail")


def _reset_code() -> str:
    return _ask("AV_OWNER_CODE", "Code from your mail")


key_file_option = click.option("--key-file", type=click.Path(dir_okay=False, path_type=Path), default=None,
                               help="Default: Aether-Vault-Admin-Key.txt on the Desktop.")


@owner.command(name="init")
@click.option("--email", required=True, help="The owner's address.")
@click.option("--own-key", is_flag=True, help="Choose the key yourself (at least 8 characters).")
@click.option("--container", default=_CONTAINER, help="The running engine container.")
@click.option("--direct", is_flag=True, help="The server runs without Docker on this computer.")
@key_file_option
def init(email: str, own_key: bool, container: str, direct: bool, key_file: Path | None) -> None:
    """Make yourself the admin. The key is written to the Desktop and never shown."""
    key = _new_key(own_key, "owner init")
    data = frame.run(area.OWNER_INIT, contracts.OwnerInit(email, key, None if direct else container,
                                                          str(key_file) if key_file else None), command="owner init")
    output.finish("owner init", data, f"You are the admin. The key is in {data['key_file']}\nMove it into a password manager and delete the file.", fg="green")


@owner.command(name="login")
@click.option("--email", required=True)
@click.option("--url", default=None, help="The server (default: the active account's).")
@key_file_option
def login(email: str, url: str | None, key_file: Path | None) -> None:
    """Sign in with the admin key (AV_OWNER_KEY, the key file or a prompt)."""
    named = str(key_file) if key_file else None
    key = os.environ.get("AV_OWNER_KEY") or owner_service.stored_key(named) or _ask("AV_OWNER_KEY", "Admin key")
    data = frame.run(area.OWNER_LOGIN, contracts.OwnerLogin(
        email=email, url=url, key=key, key_file=named, totp=os.environ.get("AV_TOTP"),
        code=os.environ.get("AV_OWNER_CODE")), command="owner login", ask_code=_mailed_code)
    output.finish("owner login", data, f"Signed in as admin on {data['url']}."
          + ("\nSet up two-step codes on your account page." if data["two_step_setup_required"] else ""), fg="green")


@owner.command(name="reset-key")
@click.option("--email", required=True)
@click.option("--url", default=None)
@click.option("--own-key", is_flag=True)
@click.option("--local", "local_only", is_flag=True, help="On the server itself, without email.")
@click.option("--wait-approval", is_flag=True, help="Wait for the button in the mail instead of typing the code.")
@click.option("--container", default=_CONTAINER)
@click.option("--direct", is_flag=True)
@key_file_option
def reset_key(email, url, own_key, local_only, wait_approval, container, direct, key_file) -> None:
    """Replace the admin key. The old key and every admin sign-in stop working."""
    key = _new_key(own_key, "owner reset-key")
    data = frame.run(area.RESET_OWNER_KEY, contracts.ResetOwnerKey(
        email=email, key=key, url=url, local_only=local_only, wait_approval=wait_approval,
        container=None if direct else container, key_file=str(key_file) if key_file else None),
        command="owner reset-key", ask_code=_reset_code)
    output.finish("owner reset-key", data, f"New admin key written to {data['key_file']}", fg="green")


@owner.command(name="grant")
@click.argument("email")
@click.option("--role", type=click.Choice(["admin", "developer"]), required=True)
def grant(email: str, role: str) -> None:
    """Make another verified account an admin or developer."""
    data = frame.run(area.GRANT_STAFF, contracts.GrantRole(email, role), command="owner grant")
    output.finish("owner grant", data, f"Granted {role}.", fg="green")


@owner.command(name="revoke")
@click.argument("email")
def revoke_role(email: str) -> None:
    """Take an account's platform role away."""
    data = frame.run(area.REVOKE_STAFF, contracts.OneEmail(email), command="owner revoke")
    output.finish("owner revoke", data, "Role removed.", fg="green")


def _legal_gaps() -> list[str]:
    """The marked gaps of the legal pages, when this runs inside a source checkout."""
    from av_areas.system.service import docs_sync

    try:
        root = docs_sync.find_root()
    except docs_sync.NotACheckout:
        return []
    return sorted(docs_sync._script(root, "build_site").legal_gaps(root))


@owner.command(name="launch-check")
@click.option("--legal-reviewed", is_flag=True, help="Terms, privacy, imprint and license texts were checked.")
@click.option("--vat-reviewed", is_flag=True, help="You know how VAT is reported.")
@click.option("--license-key-backed-up", is_flag=True, help="The private license signing key is backed up.")
def launch_check(legal_reviewed: bool, vat_reviewed: bool, license_key_backed_up: bool) -> None:
    """Check everything that must be true before real money changes hands."""
    data = frame.run(area.LAUNCH_CHECK, contracts.LaunchCheck(
        legal_reviewed, vat_reviewed, license_key_backed_up, tuple(_legal_gaps())), command="owner launch-check")
    if current_output_mode() == "json":
        if not data["passed"]:
            fail(None, "validation", "the launch check did not pass", command="owner launch-check", data=data)
        emit_json(None, "owner launch-check", data=data)
        return
    for check in data["checks"]:
        click.secho(f"{'ok ' if check['ok'] else 'NO '} {check['id']:<14} {check['detail']}",
                    fg="green" if check["ok"] else "red")
    if not data["passed"]:
        fail(None, "validation", "the launch check did not pass", command="owner launch-check", quiet_text=True)
    click.secho("All checks passed. AV_BILLING_MODE=live may now be set.", fg="green")


@owner.command(name="list")
def staff() -> None:
    """Every admin and developer."""
    data = frame.run(area.LIST_STAFF, contracts.Nothing(), command="owner list")
    if output.finish("owner list", data):
        return
    for row in data["staff"]:
        click.echo(f"{row['role']:<10} {row['email']}" + ("" if row["two_step"] else "  (no two-step codes)"))

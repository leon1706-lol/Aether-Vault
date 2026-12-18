"""av trial — the 14-day Team trial: one per verified account and computer, no payment data."""
from .core import *  # noqa: F401,F403
from .core import current_output_mode, emit_json
from . import account_api
from .device import device_hashes


@click.group(name="trial")
def trial() -> None:
    """The free Team trial."""


@trial.command(name="start")
@click.option("--account", "account_name", default=None, help="The account (default: the active one).")
def start(account_name: str) -> None:
    """Start the trial for the account's workspace."""
    _, entry, token = account_api.account_token(account_name, "trial start")
    data = account_api.call(entry["url"], "POST", "/api/account/trial", token=token, json_body=device_hashes(),
                            command="trial start")
    if current_output_mode() == "json":
        emit_json(None, "trial start", data=data)
        return
    click.secho(f"Your Team trial runs until {data['ends_at'][:10]}. Afterwards the workspace is read-only.", fg="green")


@trial.command(name="status")
@click.option("--account", "account_name", default=None, help="The account (default: the active one).")
def status(account_name: str) -> None:
    """Days left and whether the workspace can still write."""
    _, entry, token = account_api.account_token(account_name, "trial status")
    data = account_api.call(entry["url"], "GET", "/api/account/trial", token=token, command="trial status")
    if current_output_mode() == "json":
        emit_json(None, "trial status", data=data)
        return
    if not data["used"]:
        click.echo("No trial used yet: `av trial start`.")
        return
    click.echo(f"Trial ends {data['ends_at'][:10]} ({int(data['days_left'])} day(s) left)"
               + ("; the workspace is read-only" if data["read_only"] else ""))

"""av trial — the 14-day Team trial: one per verified account and computer, no payment data."""
import click

from av_cli import frame, output

from .. import area, contracts


@click.group(name="trial")
def trial() -> None:
    """The free Team trial."""


@trial.command(name="start")
@click.option("--account", "account_name", default=None, help="The account (default: the active one).")
def start(account_name: str) -> None:
    """Start the trial for the account's workspace."""
    data = frame.run(area.START_TRIAL, contracts.ForAccount(account_name), command="trial start")
    if output.finish("trial start", data):
        return
    click.secho(f"Your Team trial runs until {data['ends_at'][:10]}. Afterwards the workspace is read-only.", fg="green")


@trial.command(name="status")
@click.option("--account", "account_name", default=None, help="The account (default: the active one).")
def status(account_name: str) -> None:
    """Days left and whether the workspace can still write."""
    data = frame.run(area.TRIAL_STATUS, contracts.ForAccount(account_name), command="trial status")
    if output.finish("trial status", data):
        return
    if not data["used"]:
        click.echo("No trial used yet: `av trial start`.")
        return
    click.echo(f"Trial ends {data['ends_at'][:10]} ({int(data['days_left'])} day(s) left)"
               + ("; the workspace is read-only" if data["read_only"] else ""))

"""av cloud — optional sync of this repository to the cloud, off by default."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group(name="cloud")
def cloud() -> None:
    """Cloud sync for this repository."""


@cloud.command(name="on")
@click.option("--account", "account_name", default=None, help="The cloud account (default: the active one).")
def on(account_name: str) -> None:
    """Keep a copy of this repository's commits in the cloud."""
    data = frame.run(area.CLOUD_ON, contracts.ForAccount(account_name), command="cloud on", repo=ensure_repo)
    if output.finish("cloud on", data):
        return
    click.secho(f"Cloud sync is on ({data['url']}). `av cloud sync` uploads the history now.", fg="green")


@cloud.command(name="off")
def off() -> None:
    """Stop uploading. The copy in the cloud stays."""
    data = frame.run(area.CLOUD_OFF, contracts.Nothing(), command="cloud off", repo=ensure_repo)
    if output.finish("cloud off", data):
        return
    click.secho("Cloud sync is off. The cloud copy is kept.", fg="green")


@cloud.command(name="status")
def status() -> None:
    """Whether sync is on and what still waits for upload."""
    data = frame.run(area.CLOUD_STATUS, contracts.Nothing(), command="cloud status", repo=ensure_repo)
    if output.finish("cloud status", data):
        return
    click.echo(f"Cloud sync: {'on' if data['sync'] else 'off'}" + (f" ({data['url']}, {data['account']})" if data["url"] else ""))
    if data["pending"]:
        click.echo(f"  {data['pending']} commit(s) waiting for upload")


@cloud.command(name="sync")
def sync_cmd() -> None:
    """Upload everything the cloud does not have yet."""
    data = frame.run(area.CLOUD_SYNC, contracts.Nothing(), command="cloud sync", repo=ensure_repo)
    if output.finish("cloud sync", data):
        return
    click.secho(f"Uploaded {data['drained']} commit(s); {data['still_queued']} still waiting.", fg="green")

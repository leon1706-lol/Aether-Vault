"""av upgrade — moving a repository's owner from AV Lite to AV Main. No repository is ever converted."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts
from .edition import install_main


@click.group()
def upgrade() -> None:
    """Check or apply the step from AV Lite to AV Main. History, branches, tags and project identity stay as they are."""


@upgrade.command("check")
def upgrade_check() -> None:
    """Report the edition, the repository format and which of its data needs AV Main. Changes nothing."""
    data = frame.run(area.CHECK_UPGRADE, contracts.Nothing(), command="upgrade check", repo=ensure_repo)
    if output.finish("upgrade check", data):
        return
    click.echo(f"Edition: AV {data['edition'].capitalize()} (AV Main {'installed' if data['main_installed'] else 'not installed'})")
    click.echo(f"Repository format: {data['format']} ({'writable' if data['writable'] else data['problem']})")
    for feature in data["features"]:
        click.echo(f"  {feature['name']}: {feature['where']} ({feature['edition']})")
    click.echo(f"Local objects: {'all present' if data['objects_present'] else 'some are missing, see `av fsck`'}")
    click.echo("No repository conversion needed.")


@upgrade.command("apply")
@click.option("--yes", is_flag=True, help="Install AV Main without asking.")
def upgrade_apply(yes: bool) -> None:
    """Install AV Main if needed and record the repository format. Never rewrites commits, objects or refs."""
    data = frame.run(area.APPLY_UPGRADE, contracts.Nothing(), command="upgrade apply", repo=ensure_repo,
                     install=lambda: install_main(yes, "upgrade apply"))
    if output.finish("upgrade apply", data):
        return
    for change in data["changes"]:
        click.echo(f"- {change}")
    click.echo("No repository conversion needed." if data["changes"] else "Nothing to change.")

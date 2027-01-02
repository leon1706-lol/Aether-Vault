"""av edition — which edition is in effect, and switching between AV Lite and AV Main."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail
from av_engine import editions

from .. import area, contracts
from ..service import edition as service

LABELS = {"lite": "Lite", "main": "Main"}


def install_main(yes: bool, command: str) -> None:
    """Installs AV Main after a confirmation (required: `--yes` in JSON mode); raises through `fail` otherwise."""
    shown = " ".join(f'"{part}"' if " " in part else part for part in service.install_command())
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", f"Installing AV Main needs --yes. It runs: {shown}", command=command)
        click.echo(f"AV Main is not installed. This runs:\n\n  {shown}\n")
        if not click.confirm("Install it now?", default=False):
            fail(None, "validation", "Not installed; still AV Lite.", command=command)
    frame.run(area.INSTALL_MAIN, contracts.Nothing(), command=command)


@click.command()
@click.option("--set", "setting", type=click.Choice(editions.SETTINGS), default=None,
              help="Switch to AV Lite, AV Main (installs it after a confirmation) or back to automatic.")
@click.option("--yes", is_flag=True, help="With --set main: install without asking.")
def edition(setting: str | None, yes: bool) -> None:
    """Show which edition is in effect (AV Lite or AV Main), or switch it. Repositories are never converted."""
    if setting is not None:
        if setting == "main" and not editions.main_installed():
            install_main(yes, "edition")
        frame.run(area.SET_EDITION, contracts.SetEdition(setting), command="edition")
    data = frame.run(area.SHOW_EDITION, contracts.Nothing(), command="edition")
    if output.finish("edition", data):
        return
    click.echo(f"Aether Vault Edition: {LABELS[data['edition']]}")
    click.echo(f"Selected by: {data['source']}")
    for name, version in data["packages"].items():
        click.echo(f"  {name}: {version or 'not installed'}")
    if data["note"]:
        click.secho(data["note"], fg="yellow")
    if data["low_memory_hint"]:
        click.echo(data["low_memory_hint"])
    if setting == "lite":
        click.echo("Nothing was uninstalled. `av edition --set main` switches back.")

"""av license — a signed license key: checked offline, then redeemed on the server it pays for."""
import click

from av_cli import frame, output
from av_cli.core import find_repo_root

from .. import area, contracts


@click.group(name="license")
def license_() -> None:
    """License keys."""


@license_.command(name="install")
@click.argument("key")
@click.option("--local", "local_only", is_flag=True, help="Only store it here; do not redeem it on a server.")
@click.option("--server", "use_server", is_flag=True, help="Redeem it on this repository's registry.")
def install(key: str, local_only: bool, use_server: bool) -> None:
    """Check KEY (or a file holding it) and redeem it."""
    result = frame.run(area.INSTALL_LICENSE, contracts.InstallLicense(key, local_only, use_server),
                       command="license install", repo=find_repo_root)
    if output.finish("license install", result):
        return
    click.secho(f"License for {result['firm']}: {result['plan']}, {result['users']} user(s), until {result['ends'][:10]}."
                + ("" if result["redeemed"] else " Stored on this computer only."), fg="green")


@license_.command(name="show")
def show() -> None:
    """The license stored on this computer."""
    result = frame.run(area.SHOW_LICENSE, contracts.Nothing(), command="license show")
    if output.finish("license show", result):
        return
    click.echo(f"{result['firm']}: {result['plan']}, {result['users']} user(s), {result['state']}, until {result['ends'][:10]}")


@license_.command(name="remove")
@click.option("--server", "use_server", is_flag=True, help="Also remove it from this repository's registry.")
def remove(use_server: bool) -> None:
    """Forget the stored license."""
    data = frame.run(area.REMOVE_LICENSE, contracts.RemoveLicense(use_server), command="license remove",
                     repo=find_repo_root)
    if output.finish("license remove", data):
        return
    click.secho("License removed.", fg="green")

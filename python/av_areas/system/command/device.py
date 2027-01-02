"""av device — this computer's identity as the server would see it."""
import click

from av_cli import frame, output

from .. import area, contracts


@click.group(name="device")
def device() -> None:
    """This computer."""


@device.command(name="id")
def id_cmd() -> None:
    """The two keyed hashes used for the trial and for device-bound licenses. The raw values are never shown or sent."""
    data = frame.run(area.DEVICE_ID, contracts.Nothing(), command="device id")
    if output.finish("device id", data):
        return
    for key, value in data.items():
        click.echo(f"{key}: {value or '(could not be read)'}")

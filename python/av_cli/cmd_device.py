"""av device — this computer's identity as the server would see it."""
import click

from av_engine.device import device_hashes
from . import output


@click.group(name="device")
def device() -> None:
    """This computer."""


@device.command(name="id")
def id_cmd() -> None:
    """The two keyed hashes used for the trial and for device-bound licenses. The raw values are never shown or sent."""
    data = device_hashes()
    if output.finish("device id", data):
        return
    for key, value in data.items():
        click.echo(f"{key}: {value or '(could not be read)'}")

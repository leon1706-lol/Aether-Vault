"""av device — this computer's identity as the server would see it."""
from .core import *  # noqa: F401,F403
from .core import current_output_mode, emit_json
from .device import device_hashes


@click.group(name="device")
def device() -> None:
    """This computer."""


@device.command(name="id")
def id_cmd() -> None:
    """The two keyed hashes used for the trial and for device-bound licenses. The raw values are never shown or sent."""
    data = device_hashes()
    if current_output_mode() == "json":
        emit_json(None, "device id", data=data)
        return
    for key, value in data.items():
        click.echo(f"{key}: {value or '(could not be read)'}")

"""av quiet — keep Aether-Vault out of the way of a game, a presentation or a battery."""
import click

from av_cli import frame, output
from av_cli.core import fail

from .. import area, contracts

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _seconds(text: str) -> int:
    number, unit = text[:-1], text[-1:].lower()
    if not number.isdigit() or unit not in UNITS or int(number) == 0:
        fail(None, "validation", "--for is a number and s, m, h or d, for example 2h")
    return int(number) * UNITS[unit]


def _show(command: str, operation=area.QUIET_STATUS, request=None) -> None:
    data = frame.run(operation, request or contracts.Nothing(), command=command)
    if output.finish(command, data):
        return
    click.echo(f"Quiet mode: {'active' if data['active'] else 'not active'} (setting: {data['mode']})")
    for reason in data["reasons"]:
        click.echo(f"  because of {reason}")
    if data["until"]:
        import time

        click.echo("  until " + time.strftime("%H:%M", time.localtime(data["until"])))
    if data["programs"]:
        click.echo("  your programs: " + ", ".join(data["programs"]))


@click.group()
def quiet():
    """Keep background work and memory use down. `auto` (the default) does it by itself for full-screen programs,
    low memory and battery power."""


@quiet.command("on")
@click.option("--for", "duration", default=None, help="Only this long, for example 30m or 2h.")
def quiet_on(duration):
    """Quiet now, until `av quiet auto` or `off`, or for the time given."""
    _show("quiet on", area.QUIET_ON, contracts.QuietOn(_seconds(duration) if duration else 0))


@quiet.command("off")
def quiet_off():
    """Never quiet."""
    _show("quiet off", area.QUIET_OFF)


@quiet.command("auto")
@click.option("--add", "added", multiple=True, help="A program that asks for quiet while it runs, for example game.exe.")
@click.option("--remove", "removed", multiple=True, help="Take a program off the list.")
def quiet_auto(added, removed):
    """Quiet by itself when something asks for it (the default)."""
    _show("quiet auto", area.QUIET_AUTO, contracts.QuietPrograms(tuple(added), tuple(removed)))


@quiet.command("status")
def quiet_status():
    """Whether quiet mode is active, and why."""
    _show("quiet status")

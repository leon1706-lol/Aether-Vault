"""av quiet — keep Aether-Vault out of the way of a game, a presentation or a battery."""
import click

from . import quiet as quiet_mode
from . import quiet_rules
from .core import current_output_mode, emit_json, fail

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _seconds(text: str) -> int:
    number, unit = text[:-1], text[-1:].lower()
    if not number.isdigit() or unit not in UNITS or int(number) == 0:
        fail(None, "validation", "--for is a number and s, m, h or d, for example 2h")
    return int(number) * UNITS[unit]


def _show(command: str) -> None:
    data = quiet_mode.status()
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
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
    import time

    until = int(time.time()) + _seconds(duration) if duration else 0
    quiet_mode.save({**quiet_mode.load(), "mode": quiet_rules.ON, "until": until})
    _show("quiet on")


@quiet.command("off")
def quiet_off():
    """Never quiet."""
    quiet_mode.save({**quiet_mode.load(), "mode": quiet_rules.OFF, "until": 0})
    _show("quiet off")


@quiet.command("auto")
@click.option("--add", "added", multiple=True, help="A program that asks for quiet while it runs, for example game.exe.")
@click.option("--remove", "removed", multiple=True, help="Take a program off the list.")
def quiet_auto(added, removed):
    """Quiet by itself when something asks for it (the default)."""
    settings = quiet_mode.load()
    gone = {name.lower() for name in removed}
    programs = [p for p in settings["programs"] if p.lower() not in gone]
    for name in added:
        if name.lower() not in {p.lower() for p in programs}:
            programs.append(name)
    quiet_mode.save({**settings, "mode": quiet_rules.AUTO, "until": 0, "programs": programs})
    _show("quiet auto")


@quiet.command("status")
def quiet_status():
    """Whether quiet mode is active, and why."""
    _show("quiet status")

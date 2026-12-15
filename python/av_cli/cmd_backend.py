"""av backend — start, stop and inspect the local registry backend, and control whether the desktop app starts it itself."""
import click

from .core import current_output_mode, emit_json, fail


def _report(command: str, data: dict, text: str, fg: str = "green") -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.secho(text, fg=fg)


@click.group()
def backend() -> None:
    """Control the local registry backend (the Docker stack) and the desktop app's auto-start."""


@backend.command("status")
def backend_status() -> None:
    """Show whether the backend answers, whether Docker is usable and whether auto-start is on."""
    from . import backend as engine

    info = engine.status()
    _report("backend status", info,
            f"backend: {'running' if info['running'] else 'stopped'} ({info['url']})\n"
            f"docker: {'ready' if info['docker'] else 'not available'}\n"
            f"auto-start: {'on' if info['autostart'] else 'off'}",
            fg="green" if info["running"] else "yellow")


@backend.command("start")
def backend_start() -> None:
    """Start the backend if it is not already running."""
    from . import backend as engine

    result = engine.start()
    if not (result["started"] or result["already_running"]):
        fail(None, "validation", result["message"], command="backend start", data=result)
    _report("backend start", result, result["message"])


@backend.command("stop")
def backend_stop() -> None:
    """Stop the backend containers (data is kept)."""
    from . import backend as engine

    result = engine.stop()
    if not result["stopped"]:
        fail(None, "validation", result["message"], command="backend stop", data=result)
    _report("backend stop", result, result["message"])


@backend.command("autostart")
@click.argument("state", type=click.Choice(["on", "off", "status"]), default="status")
def backend_autostart(state: str) -> None:
    """Turn the desktop app's automatic backend start on or off (shared with its Backend menu)."""
    from . import backend as engine

    if state != "status":
        engine.set_autostart(state == "on")
    enabled = engine.autostart_enabled()
    _report("backend autostart", {"autostart": enabled}, f"auto-start: {'on' if enabled else 'off'}")

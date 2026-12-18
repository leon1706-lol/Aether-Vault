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


service_argument = click.argument("service", required=False, type=click.Choice(["postgres", "redis", "engine", "all"]))


def _finish(command: str, result: dict) -> None:
    if not result["ok"]:
        fail(None, "validation", result["message"], command=command, data=result)
    _report(command, result, result["message"])


def _confirm_stop(engine, service: str | None, force: bool, command: str) -> None:
    """Pulling the database or cache from under a running engine needs a yes."""
    if force or service is None or not engine.needed_by_engine(service):
        return
    message = f"The engine is running and uses {service}."
    if current_output_mode() == "json":
        fail(None, "validation", f"{message} Pass --force to stop it anyway.", command=command,
             data={"reason": "engine_running"})
    click.confirm(f"{message} Stop it anyway?", abort=True)


@backend.command("status")
@service_argument
def backend_status(service: str | None) -> None:
    """Show whether the backend answers, whether Docker is usable and which services run."""
    from . import backend as engine

    info = engine.status()
    info["services"] = engine.services()
    if service and service != "all":
        info["services"] = {service: info["services"][service]}
    lines = "".join(f"\n  {name}: {'running' if one['running'] else 'stopped'}" for name, one in info["services"].items())
    _report("backend status", info,
            f"backend: {'running' if info['running'] else 'stopped'} ({info['url']})\n"
            f"docker: {'ready' if info['docker'] else 'not available'}\n"
            f"auto-start: {'on' if info['autostart'] else 'off'}{lines}",
            fg="green" if info["running"] else "yellow")


@backend.command("start")
@service_argument
def backend_start(service: str | None) -> None:
    """Start the backend, or one service of it."""
    from . import backend as engine

    if service:
        _finish("backend start", engine.start_service(service))
        return
    result = engine.start()
    if not (result["started"] or result["already_running"]):
        fail(None, "validation", result["message"], command="backend start", data=result)
    _report("backend start", result, result["message"])


@backend.command("stop")
@service_argument
@click.option("--force", is_flag=True, help="Stop the database or cache although the engine runs.")
def backend_stop(service: str | None, force: bool) -> None:
    """Stop the backend or one service (containers and data are kept)."""
    from . import backend as engine

    _confirm_stop(engine, service, force, "backend stop")
    if service:
        _finish("backend stop", engine.stop_service(service))
        return
    result = engine.stop()
    if not result["stopped"]:
        fail(None, "validation", result["message"], command="backend stop", data=result)
    _report("backend stop", result, result["message"])


@backend.command("restart")
@service_argument
@click.option("--force", is_flag=True, help="Restart the database or cache although the engine runs.")
def backend_restart(service: str | None, force: bool) -> None:
    """Stop and start the backend or one service."""
    from . import backend as engine

    _confirm_stop(engine, service, force, "backend restart")
    _finish("backend restart", engine.restart_service(service or "all"))


@backend.command("logs")
@service_argument
@click.option("--tail", default=100, show_default=True, type=click.IntRange(1, 10_000))
def backend_logs(service: str | None, tail: int) -> None:
    """The last log lines of the backend or one service."""
    from . import backend as engine

    result = engine.logs(service or "all", tail)
    if not result["ok"]:
        fail(None, "validation", result["message"], command="backend logs", data=result)
    if current_output_mode() == "json":
        emit_json(None, "backend logs", data=result)
        return
    for name, text in result["logs"].items():
        click.secho(f"--- {name}", fg="cyan")
        click.echo(text)


@backend.command("autostart")
@click.argument("state", type=click.Choice(["on", "off", "status"]), default="status")
def backend_autostart(state: str) -> None:
    """Turn the desktop app's automatic backend start on or off (shared with its Backend menu)."""
    from . import backend as engine

    if state != "status":
        engine.set_autostart(state == "on")
    enabled = engine.autostart_enabled()
    _report("backend autostart", {"autostart": enabled}, f"auto-start: {'on' if enabled else 'off'}")

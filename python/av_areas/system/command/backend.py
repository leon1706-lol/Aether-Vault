"""av backend — start, stop and inspect the local registry backend, and control whether the desktop app starts it itself."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail

from .. import area, contracts


def _compose_file():
    from av_cli import docker_runtime
    from av_cli import main as root

    return docker_runtime.resolve_compose_file(root._find_source_root())[0]


def _report(command: str, data: dict, text: str, fg: str = "green") -> None:
    if not output.finish(command, data):
        click.secho(text, fg=fg)


@click.group()
def backend() -> None:
    """Control the local registry backend (the Docker stack) and the desktop app's auto-start."""


service_argument = click.argument("service", required=False, type=click.Choice(["postgres", "redis", "engine", "all"]))


def _run(operation, request, command: str):
    def confirm(service: str) -> None:
        message = f"The engine is running and uses {service}."
        if current_output_mode() == "json":
            fail(None, "validation", f"{message} Pass --force to stop it anyway.", command=command,
                 data={"reason": "engine_running"})
        click.confirm(f"{message} Stop it anyway?", abort=True)

    return frame.run(operation, request, command=command, confirm=confirm, compose_file=_compose_file)


@backend.command("status")
@service_argument
def backend_status(service: str | None) -> None:
    """Show whether the backend answers, whether Docker is usable and which services run."""
    info = _run(area.BACKEND_STATUS, contracts.Service(service), "backend status")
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
    result = _run(area.START_BACKEND, contracts.Service(service), "backend start")
    _report("backend start", result, result["message"])


@backend.command("stop")
@service_argument
@click.option("--force", is_flag=True, help="Stop the database or cache although the engine runs.")
def backend_stop(service: str | None, force: bool) -> None:
    """Stop the backend or one service (containers and data are kept)."""
    result = _run(area.STOP_BACKEND, contracts.StopService(service, force), "backend stop")
    _report("backend stop", result, result["message"])


@backend.command("restart")
@service_argument
@click.option("--force", is_flag=True, help="Restart the database or cache although the engine runs.")
def backend_restart(service: str | None, force: bool) -> None:
    """Stop and start the backend or one service."""
    result = _run(area.RESTART_BACKEND, contracts.StopService(service, force), "backend restart")
    _report("backend restart", result, result["message"])


@backend.command("logs")
@service_argument
@click.option("--tail", default=100, show_default=True, type=click.IntRange(1, 10_000))
def backend_logs(service: str | None, tail: int) -> None:
    """The last log lines of the backend or one service."""
    result = _run(area.BACKEND_LOGS, contracts.Logs(service, tail), "backend logs")
    if output.finish("backend logs", result):
        return
    for name, text in result["logs"].items():
        click.secho(f"--- {name}", fg="cyan")
        click.echo(text)


@backend.command("autostart")
@click.argument("state", type=click.Choice(["on", "off", "status"]), default="status")
def backend_autostart(state: str) -> None:
    """Turn the desktop app's automatic backend start on or off (shared with its Backend menu)."""
    wanted = None if state == "status" else state == "on"
    data = _run(area.BACKEND_AUTOSTART, contracts.Autostart(wanted), "backend autostart")
    _report("backend autostart", data, f"auto-start: {'on' if data['autostart'] else 'off'}")

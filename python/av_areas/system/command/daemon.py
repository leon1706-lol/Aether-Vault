"""`av daemon start/stop/status/restart` -- the opt-in background command executor. See `av_cli/daemon.py` for the
design invariants."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


@click.group()
def daemon() -> None:
    """Manage the optional `av` background daemon (opt-in; off by default).

    A warm interpreter that serves `add`/`status`/`commit` without paying Python's own
    startup cost on every invocation. Never auto-starts unless AV_DAEMON=1 or
    `.av/config`'s `"daemon": {"enabled": true}` is set -- running `av daemon start` IS
    the opt-in otherwise. Falls back to the normal in-process path silently on any failure;
    it can only make `av` faster, never change what a command does.
    """


def _cli_version() -> str:
    from av_cli import __version__

    return __version__


def _run(operation, request):
    return frame.run(operation, request, command="daemon", repo=ensure_repo)


@daemon.command("start")
@click.option("--idle-timeout", type=float, default=None,
              help="Seconds of inactivity before the daemon exits on its own (default: 900).")
@click.option("--foreground", is_flag=True, default=False,
              help="Run in this process instead of spawning a detached background one -- for debugging.")
def daemon_start(idle_timeout: float | None, foreground: bool) -> None:
    """Start the daemon for the current repo, if one isn't already running."""
    repo_root = ensure_repo()
    cli_version = _cli_version()
    if foreground and not _run(area.DAEMON_STATUS, contracts.DaemonVersion(cli_version))["running"]:
        from av_cli import daemon as process

        if not output.machine_readable():
            click.secho("Running daemon in the foreground (Ctrl+C to stop)...", fg="cyan")
        process.run(repo_root, cli_version, **({} if idle_timeout is None else {"idle_timeout": idle_timeout}))
        return

    done = _run(area.START_DAEMON, contracts.StartDaemon(cli_version, idle_timeout))
    status = done["status"]
    if done["already_running"]:
        if not output.finish("daemon", {"action": "start", "already_running": True, **status}):
            click.secho(f"Daemon already running (pid {status.get('pid')}).", fg="yellow")
    elif output.finish("daemon", {"action": "start", "started": status is not None, **(status or {})}):
        return
    elif status:
        click.secho(f"Daemon started (pid {status.get('pid')}).", fg="green")
    else:
        click.secho("Daemon spawn requested, but it hasn't reported ready yet -- "
                    "check `av daemon status` shortly.", fg="yellow")


@daemon.command("stop")
def daemon_stop() -> None:
    """Stop the daemon running for the current repo, if any."""
    done = _run(area.STOP_DAEMON, contracts.DaemonVersion(_cli_version()))
    if output.finish("daemon", {"action": "stop", **done}):
        return
    if not done["was_running"]:
        click.secho("No daemon running for this repo.", fg="yellow")
        return
    click.secho("Daemon stopped." if done["stopped"] else
                "Daemon's state file removed (process may have already exited).", fg="green")


@daemon.command("status")
def daemon_status() -> None:
    """Show whether a daemon is running for the current repo."""
    status = _run(area.DAEMON_STATUS, contracts.DaemonVersion(_cli_version()))
    if output.finish("daemon", status):
        return
    if not status["running"]:
        click.secho("No daemon running for this repo.", fg="yellow")
        return
    click.secho("Daemon is running:", fg="green")
    click.echo(f"  pid          : {status.get('pid')}")
    click.echo(f"  cli_version  : {status.get('cli_version')}")
    click.echo(f"  protocol     : {status.get('protocol')}")
    click.echo(f"  repo_root    : {status.get('repo_root')}")
    click.echo(f"  endpoint     : {status.get('endpoint')}")
    # V1.6.0 (WS6.1): populated once the daemon has served/refreshed its state file at
    # least once; absent (not blank) on an older state file left by a not-yet-restarted
    # daemon from before this field existed.
    if "uptime_s" in status:
        click.echo(f"  uptime_s     : {status['uptime_s']}")
    if "requests_served" in status:
        click.echo(f"  requests     : {status['requests_served']}")
    if "rss_mb" in status:
        click.echo(f"  rss_mb       : {status['rss_mb']}")
    if "peak_rss_mb" in status:
        click.echo(f"  peak_rss_mb  : {status['peak_rss_mb']}")
    if "trimmed" in status:
        click.echo(f"  trimmed      : {status['trimmed']}")


@daemon.command("restart")
@click.pass_context
def daemon_restart(ctx: click.Context) -> None:
    """Stop then start the daemon for the current repo."""
    ctx.invoke(daemon_stop)
    ctx.invoke(daemon_start, idle_timeout=None, foreground=False)

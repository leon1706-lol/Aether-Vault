"""`av bridge`: keep using another tool's commands while its files are stored in AV. Only that tool's local settings are
changed, after they are shown, and `remove` puts them back."""
from __future__ import annotations

import sys
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail

from .. import area, contracts
from ..service.bridges import SETUP


def _at_terminal() -> bool:
    from av_cli import ui

    return ui.can_ask()


def _run(operation, request, **hooks):
    return frame.run(operation, request, command="bridge", **hooks)


def _here() -> str:
    return str(Path.cwd().resolve())


@click.group()
def bridge() -> None:
    """Git LFS, DVC and MLflow storing in AV: setup, serve, status, remove."""


@bridge.command("setup")
@click.argument("tool", type=click.Choice(sorted(SETUP)))
@click.option("--repo", type=click.Path(file_okay=False), help="AV repository that keeps the files (default: this project).")
@click.option("--yes", is_flag=True, help="Do not ask.")
def bridge_setup(tool: str, repo: str | None, yes: bool) -> None:
    """Store the files of TOOL in AV."""
    def confirm(heading: str, changes: dict[str, str]) -> None:
        if yes:
            return
        if current_output_mode() == "json" or not _at_terminal():
            fail(None, "validation", "add --yes to confirm the changes", command="bridge", data={"changes": changes})
        click.echo(heading)
        for key, value in changes.items():
            click.echo(f"  {key} = {value}")
        click.confirm("Continue?", abort=True)

    done = _run(area.SETUP_BRIDGE, contracts.BridgeTool(tool, _here(), repo), confirm=confirm)
    if not output.finish("bridge", done["answer"]):
        click.echo(done["told"])


@bridge.command("serve")
def bridge_serve() -> None:
    """The local server DVC pushes to and pulls from. Stop it with Ctrl+C."""
    def serving(answer: dict) -> None:
        if not output.finish("bridge", answer):
            click.echo(f"Serving DVC on 127.0.0.1:{answer['serving'].rsplit(':', 1)[1]}, storing in {answer['repo']}. "
                       "Stop with Ctrl+C.")

    _run(area.SERVE_BRIDGE, contracts.Folder(_here()), serving=serving)


@bridge.command("status")
def bridge_status() -> None:
    """What this project's tools store in AV."""
    result = _run(area.BRIDGE_STATUS, contracts.Folder(_here()))
    if not output.finish("bridge", result):
        for name, found in result.items():
            click.echo(f"{name}: stores in {found['repo']}" if found["active"] else f"{name}: not bridged")


@bridge.command("remove")
@click.argument("tool", type=click.Choice(sorted(SETUP)))
def bridge_remove(tool: str) -> None:
    """Put the tool's settings back. The stored files stay in AV."""
    removed = _run(area.REMOVE_BRIDGE, contracts.BridgeTool(tool, _here()))
    note = "Experiments keep their address; give new ones another." if tool == "mlflow" else ""
    if not output.finish("bridge", removed):
        click.echo(f"Removed the {tool} bridge. Files already stored stay in AV. {note}".strip())


@bridge.command("lfs-agent", hidden=True)
def bridge_lfs_agent() -> None:
    """Run by git-lfs, not by hand."""
    _run(area.LFS_AGENT, contracts.Folder(_here()), input=sys.stdin, output=sys.stdout)

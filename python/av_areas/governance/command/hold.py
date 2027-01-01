"""av hold: legal hold on the registry. Nothing may delete a held project's data until the hold is released."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _line(row: dict) -> str:
    state = f"released {row['released_at'][:10]} by {row['released_by']}" if row["released_at"] else "held"
    return f"{row['project_id']}  {state}  since {row['set_at'][:10]} by {row['set_by']}: {row['reason']}"


@click.group()
def hold() -> None:
    """Legal hold: protect a project's data from deletion."""


@hold.command(name="set")
@click.argument("project")
@click.option("--reason", required=True, help="Why the data is held. Recorded in the audit log.")
def hold_set(project: str, reason: str) -> None:
    """Hold PROJECT (name or id)."""
    data = frame.run(area.SET_HOLD, contracts.SetHold(project, reason), repo=ensure_repo)
    output.finish("hold set", data, f"Held: nothing can delete the data of '{project}' until the hold is released.")


@hold.command(name="list")
@click.option("--released", is_flag=True, help="Released holds too.")
def hold_list(released: bool) -> None:
    """The holds of this workspace."""
    found = frame.run(area.LIST_HOLDS, contracts.ListHolds(released), repo=ensure_repo)
    output.finish("hold list", found, "\n".join(map(_line, found["holds"])) or "No project is held.")


@hold.command(name="show")
@click.argument("project")
def hold_show(project: str) -> None:
    """The hold history of PROJECT."""
    data = frame.run(area.SHOW_HOLD, contracts.OneProject(project), repo=ensure_repo)
    output.finish("hold show", data, "\n".join(map(_line, data["history"])) or f"'{project}' was never held.")


@hold.command(name="release")
@click.argument("project")
@click.option("--reason", required=True, help="Why the hold ends. Recorded in the audit log.")
def hold_release(project: str, reason: str) -> None:
    """Release the hold on PROJECT."""
    data = frame.run(area.RELEASE_HOLD, contracts.SetHold(project, reason), repo=ensure_repo)
    output.finish("hold release", data, f"Released: the data of '{project}' can be deleted again.")

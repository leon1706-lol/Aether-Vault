"""av hold — legal hold on the registry: nothing may delete a held project's data until the hold is released."""
import click

from .cmd_trash import _call, _project_id
from . import output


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
    project_id = _project_id("hold set", project)
    data = _call("hold set", "POST", f"/api/holds/{project_id}", json_body={"reason": reason})
    output.finish("hold set", data, f"Held: nothing can delete the data of '{project}' until the hold is released.")


@hold.command(name="list")
@click.option("--released", is_flag=True, help="Released holds too.")
def hold_list(released: bool) -> None:
    """The holds of this workspace."""
    rows = _call("hold list", "GET", "/api/holds", params={"released": "true"} if released else None)
    output.finish("hold list", {"holds": rows}, "\n".join(map(_line, rows)) or "No project is held.")


@hold.command(name="show")
@click.argument("project")
def hold_show(project: str) -> None:
    """The hold history of PROJECT."""
    data = _call("hold show", "GET", f"/api/holds/{_project_id('hold show', project)}")
    output.finish("hold show", data, "\n".join(map(_line, data["history"])) or f"'{project}' was never held.")


@hold.command(name="release")
@click.argument("project")
@click.option("--reason", required=True, help="Why the hold ends. Recorded in the audit log.")
def hold_release(project: str, reason: str) -> None:
    """Release the hold on PROJECT."""
    project_id = _project_id("hold release", project)
    data = _call("hold release", "POST", f"/api/holds/{project_id}/release", json_body={"reason": reason},
                 missing=f"'{project}' is not held.")
    output.finish("hold release", data, f"Released: the data of '{project}' can be deleted again.")

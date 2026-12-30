"""av project delete / av trash — delete projects and branches on the server and bring them back."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail
from . import admin_http


def _done(command: str, data: dict, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.echo(text)


def _call(command: str, method: str, path: str, missing: str = "Not found.", **request):
    return admin_http.call(ensure_repo(), command, method, path, missing=missing, **request)


def _project_id(command: str, name: str) -> str:
    """NAME is a project's name or id; a name used by two projects must be given as an id."""
    projects = _call(command, "GET", "/api/projects")["projects"]
    matches = [p["project_id"] for p in projects if p["project_id"] == name] \
        or [p["project_id"] for p in projects if p["project_name"] == name]
    if not matches:
        fail(None, "validation", f"No project '{name}' on the registry.", command=command)
    if len(set(matches)) > 1:
        fail(None, "validation", f"'{name}' names several projects; give the id: {', '.join(sorted(set(matches)))}",
             command=command)
    return matches[0]


@click.group()
def project() -> None:
    """Projects on the registry."""


@project.command(name="delete")
@click.argument("name")
@click.option("--yes", is_flag=True, help="Do not ask.")
def project_delete(name: str, yes: bool) -> None:
    """Move a project to the trash. Local repositories are not touched."""
    command = "project delete"
    project_id = _project_id(command, name)
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to delete a project.", command=command)
        click.confirm(f"Move project '{name}' to the trash?", abort=True)
    data = _call(command, "DELETE", f"/api/projects/{project_id}", missing=f"No project '{name}'.")
    _done(command, data, f"In the trash until {data['purge_at'][:10]}: `av trash restore {data['id']}` brings it back.")


@click.group()
def trash() -> None:
    """Deleted projects and branches."""


@trash.command(name="list")
def trash_list() -> None:
    """What can still be restored."""
    items = _call("trash list", "GET", "/api/trash")
    _done("trash list", {"items": items},
          "\n".join(f"{i['id']}  {i['kind']:<8} {i['name']}  until {i['purge_at'][:10]}" for i in items)
          or "The trash is empty.")


@trash.command(name="restore")
@click.argument("trash_id")
def trash_restore(trash_id: str) -> None:
    """Bring a deleted project or branch back."""
    data = _call("trash restore", "POST", f"/api/trash/{trash_id}/restore", missing="Not in the trash.")
    _done("trash restore", data, f"Restored {data['kind']} '{data['name']}'.")


@trash.command(name="empty")
@click.option("--yes", is_flag=True, help="Do not ask.")
def trash_empty(yes: bool) -> None:
    """Purge everything in the trash now. This cannot be undone."""
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to purge the trash.", command="trash empty")
        click.confirm("Delete everything in the trash for good?", abort=True)
    data = _call("trash empty", "POST", "/api/trash/empty")
    _done("trash empty", data, f"Purged {data['purged']} item(s).")

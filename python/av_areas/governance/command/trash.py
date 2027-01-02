"""av project delete / av trash: delete projects and branches on the registry and bring them back."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts


@click.group()
def project() -> None:
    """Projects on the registry."""


@project.command(name="delete")
@click.argument("name")
@click.option("--yes", is_flag=True, help="Do not ask.")
def project_delete(name: str, yes: bool) -> None:
    """Move a project to the trash. Local repositories are not touched."""
    command = "project delete"

    def confirm() -> None:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to delete a project.", command=command)
        click.confirm(f"Move project '{name}' to the trash?", abort=True)

    data = frame.run(area.DELETE_PROJECT, contracts.OneProject(name), repo=ensure_repo,
                     confirm=None if yes else confirm)
    output.finish(command, data, f"In the trash until {data['purge_at'][:10]}: `av trash restore {data['id']}` brings it back.")


@click.group()
def trash() -> None:
    """Deleted projects and branches."""


@trash.command(name="list")
def trash_list() -> None:
    """What can still be restored."""
    found = frame.run(area.LIST_TRASH, contracts.Nothing(), repo=ensure_repo)
    output.finish("trash list", found, "\n".join(f"{i['id']}  {i['kind']:<8} {i['name']}  until {i['purge_at'][:10]}"
                                                 for i in found["items"]) or "The trash is empty.")


@trash.command(name="restore")
@click.argument("trash_id")
def trash_restore(trash_id: str) -> None:
    """Bring a deleted project or branch back."""
    data = frame.run(area.RESTORE_ITEM, contracts.OneItem(trash_id), repo=ensure_repo)
    output.finish("trash restore", data, f"Restored {data['kind']} '{data['name']}'.")


@trash.command(name="empty")
@click.option("--yes", is_flag=True, help="Do not ask.")
def trash_empty(yes: bool) -> None:
    """Purge everything in the trash now. This cannot be undone."""
    if not yes:
        if current_output_mode() == "json":
            fail(None, "validation", "Pass --yes to purge the trash.", command="trash empty")
        click.confirm("Delete everything in the trash for good?", abort=True)
    data = frame.run(area.EMPTY_TRASH, contracts.Nothing(), repo=ensure_repo)
    output.finish("trash empty", data, f"Purged {data['purged']} item(s).")

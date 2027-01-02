"""av page: a public page and badge for this model."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts


def _run(operation, command: str, **hooks):
    return frame.run(operation, contracts.Nothing(), repo=ensure_repo, command=command, **hooks)


@click.group(name="page")
def page() -> None:
    """A public page and badge for this model: lineage and metrics, no files."""


@page.command(name="publish")
@click.option("--yes", "-y", is_flag=True, help="Do not ask first.")
def page_publish(yes: bool) -> None:
    """Make the current project's lineage and metrics public."""
    def confirm() -> None:
        if yes:
            return
        if current_output_mode() == "json":
            fail(None, "validation", "Publishing makes lineage and metrics public: confirm with --yes.",
                 command="page publish")
        click.confirm("Anyone with the link will see the version list and metrics. Publish?", abort=True)

    data = _run(area.PUBLISH_PAGE, "page publish", confirm=confirm)
    output.finish("page publish", data, f"Public: {data['url']}\nBadge: {data['url']}/badge.svg")


@page.command(name="list")
def page_list() -> None:
    """This workspace's public pages."""
    data = _run(area.LIST_PAGES, "page list")
    output.finish("page list", data, "\n".join(
        f"{r['project_id']}  {r['path']}  {'published' if r['published'] else 'withdrawn'}  reports: {r['reports']}"
        for r in data["pages"]) or "No public pages.")


@page.command(name="withdraw")
def page_withdraw() -> None:
    """Take the current project's page offline."""
    data = _run(area.WITHDRAW_PAGE, "page withdraw")
    output.finish("page withdraw", data, "Withdrawn.")

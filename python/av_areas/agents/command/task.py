"""av task: curriculum task, difficulty-ramp and held-out probe proposals."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


@click.group()
def task() -> None:
    """Propose and track curriculum tasks / difficulty ramps / held-out probes."""


@task.command("propose")
@click.argument("title")
@click.option("--description", default=None)
@click.option("--difficulty", default=None)
def task_propose(title: str, description: str | None, difficulty: str | None) -> None:
    body = _run(area.PROPOSE_TASK, contracts.ProposeTask(title, description, difficulty))
    if output.finish("task propose", body):
        return
    click.secho(f"Task '{title}' proposed ({body['id'][:8]}).", fg="green")


@task.command("list")
@click.option("--project", "project_id", default=None)
@click.option("--status", "status_filter", type=click.Choice(["proposed", "accepted", "rejected"]),
              default=None)
def task_list(project_id: str | None, status_filter: str | None) -> None:
    found = _run(area.LIST_TASKS, contracts.ListTasks(project_id, status_filter))
    if output.finish("task list", found):
        return
    for r in found["tasks"]:
        click.echo(f"  [{r['status']:>8}] {r['id'][:8]}  {r['title']}"
                   + (f" (difficulty: {r['difficulty']})" if r.get("difficulty") else ""))


@task.command("accept")
@click.argument("task_id")
def task_accept(task_id: str) -> None:
    body = _run(area.SET_TASK_STATUS, contracts.SetTaskStatus(task_id, "accepted"))
    if output.finish("task accept", body):
        return
    click.secho(f"Task {task_id} accepted.", fg="green")


@task.command("reject")
@click.argument("task_id")
def task_reject(task_id: str) -> None:
    body = _run(area.SET_TASK_STATUS, contracts.SetTaskStatus(task_id, "rejected"))
    if output.finish("task reject", body):
        return
    click.secho(f"Task {task_id} rejected.", fg="yellow")

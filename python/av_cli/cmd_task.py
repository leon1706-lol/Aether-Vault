"""av task — curriculum task/difficulty-ramp proposals (v1.3.1, RSI R2: todo.md B.8)."""
import click

from av_engine.repo import load_config

from .core import ensure_repo
from . import online
from . import output

_WHY = "tasks are server-authoritative."


@click.group()
def task() -> None:
    """Propose and track curriculum tasks / difficulty ramps / held-out probes."""


@task.command("propose")
@click.argument("title")
@click.option("--description", default=None)
@click.option("--difficulty", default=None)
def task_propose(title: str, description: str | None, difficulty: str | None) -> None:
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = online.require(repo_root, _WHY)
    body = online.call(client, "post", "/api/tasks", failed="Registry rejected the task", json={
        "project_id": cfg["project_id"], "title": title, "description": description,
        "difficulty": difficulty,
    })
    if output.finish("task propose", body):
        return
    click.secho(f"Task '{title}' proposed ({body['id'][:8]}).", fg="green")


@task.command("list")
@click.option("--project", "project_id", default=None)
@click.option("--status", "status_filter", type=click.Choice(["proposed", "accepted", "rejected"]),
              default=None)
def task_list(project_id: str | None, status_filter: str | None) -> None:
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = online.require(repo_root, _WHY)
    params = {"project_id": project_id or cfg.get("project_id")}
    if status_filter:
        params["status"] = status_filter
    rows = (online.look(client, "/api/tasks", params=params) or {}).get("tasks", [])
    if output.finish("task list", {"tasks": rows}):
        return
    for r in rows:
        click.echo(f"  [{r['status']:>8}] {r['id'][:8]}  {r['title']}"
                  + (f" (difficulty: {r['difficulty']})" if r.get("difficulty") else ""))


def _set_status(task_id: str, status: str) -> dict:
    repo_root = ensure_repo()
    client = online.require(repo_root, _WHY)
    answer = online.call(client, "post", f"/api/tasks/{task_id}/status", json={"status": status},
        failed=f"Could not set task {task_id} to {status!r}")
    return answer


@task.command("accept")
@click.argument("task_id")
def task_accept(task_id: str) -> None:
    body = _set_status(task_id, "accepted")
    if output.finish("task accept", body):
        return
    click.secho(f"Task {task_id} accepted.", fg="green")


@task.command("reject")
@click.argument("task_id")
def task_reject(task_id: str) -> None:
    body = _set_status(task_id, "rejected")
    if output.finish("task reject", body):
        return
    click.secho(f"Task {task_id} rejected.", fg="yellow")

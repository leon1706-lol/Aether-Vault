"""Prefect: a task that commits what a flow wrote, under the flow run's id.

    from av_plugins.prefect import commit_task
    commit_task(["data/features.parquet"], "features built", repo="/work/project")
"""
from ._shared import commit_outputs, missing, require_main

try:
    from prefect import task
    from prefect.runtime import flow_run
except ImportError as exc:
    raise missing("commit_task", "Prefect", "prefect") from exc


@task(name="aether-vault-commit")
def commit_task(paths: list[str], message: str, repo: str | None = None) -> str | None:
    require_main("commit_task")
    return commit_outputs(paths, message, repo=repo, tags=("prefect",), run_id=flow_run.id or None)

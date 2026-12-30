"""Airflow: an operator that commits what earlier tasks wrote, under the DAG run's id.

    from av_plugins.airflow import AetherVaultCommitOperator
    AetherVaultCommitOperator(task_id="version", paths=["data/features.parquet"], repo="/work/project")
"""
from ._shared import commit_outputs, missing, require_main

try:
    from airflow.sdk import BaseOperator
except ImportError:
    try:
        from airflow.models import BaseOperator
    except ImportError as exc:
        raise missing("AetherVaultCommitOperator", "Apache Airflow", "airflow") from exc


class AetherVaultCommitOperator(BaseOperator):
    template_fields = ("paths", "repo", "message")

    def __init__(self, *, paths: list[str], repo: str, message: str = "{{ dag.dag_id }} {{ ds }}", **kwargs):
        super().__init__(**kwargs)
        require_main("AetherVaultCommitOperator")
        self.paths, self.repo, self.message = paths, repo, message

    def execute(self, context):
        run = context.get("run_id") or ""
        return commit_outputs(self.paths, self.message, repo=self.repo, tags=("airflow",), run_id=run or None)

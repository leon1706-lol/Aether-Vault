"""MLflow compatibility layer: import existing MLflow runs into Aether-Vault.

Usage:
    from av_plugins.mlflow import import_run
    import_run("a1b2c3d4e5f6")
"""
from pathlib import Path


from av_areas.integrations.service import backfill

from ._shared import commit_scoped, resolve_repo_root

try:
    from mlflow.tracking import MlflowClient
except ImportError as exc:
    raise ImportError(
        "import_run requires MLflow. Install it with `pip install aether-vault[mlflow]`."
    ) from exc


def import_run(
    run_id: str,
    repo_root: Path | str,
    tracking_uri: str | None = None,
    tag: str | None = None,
) -> None:
    """Downloads an existing MLflow run's artifacts and commits them into Aether-Vault.
    Numeric metrics are attached as commit metrics; string params become tags. Artifacts
    download into `<repo_root>/mlflow_imports/<run_id>/` since `av add` requires every
    staged path to live under the repo root. `repo_root` is required -- unlike
    `import_checkpoint()`, an MLflow run has no artifact path of its own to resolve a root
    from before any files are downloaded."""
    backfill.mlflow_run(run_id, resolve_repo_root(Path(repo_root)), tracking_uri, tag,
                        client=MlflowClient(tracking_uri=tracking_uri), committer=commit_scoped)

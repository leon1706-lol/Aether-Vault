"""av import-*: one checkpoint or run that was made before av watched it."""
import click

from av_cli import frame
from av_cli.core import ensure_repo

from .. import area, contracts


def _run(operation, request):
    return frame.run(operation, request, repo=ensure_repo)


def _whole_project(source: str) -> None:
    click.echo(f"For a whole project use `av migrate from {source} PATH`.")


def _checkpoint(kind: str, label: str, path: str, tag: str | None) -> None:
    _run(area.IMPORT_CHECKPOINT, contracts.ImportCheckpoint(kind, path, tag))
    click.secho(f"Imported {label} checkpoint: {path}", fg="green")
    _whole_project("folder")


@click.command("import-lightning")
@click.argument("checkpoint_path", type=click.Path(exists=True))
@click.option("--tag", default=None, help="Additional tag to attach to the imported commit.")
def import_lightning(checkpoint_path: str, tag: str | None) -> None:
    """Backfill a pre-existing PyTorch Lightning checkpoint not captured live by the callback."""
    _checkpoint("lightning", "Lightning", checkpoint_path, tag)


@click.command("import-transformers")
@click.argument("checkpoint_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--tag", default=None, help="Additional tag to attach to the imported commit.")
def import_transformers(checkpoint_dir: str, tag: str | None) -> None:
    """Backfill a pre-existing HuggingFace Transformers checkpoint directory."""
    _checkpoint("transformers", "Transformers", checkpoint_dir, tag)


@click.command("import-mlflow")
@click.argument("run_id")
@click.option("--tracking-uri", default=None, help="MLflow tracking URI (defaults to MLflow's own resolution).")
@click.option("--tag", default=None, help="Additional tag to attach to the imported commit.")
def import_mlflow(run_id: str, tracking_uri: str | None, tag: str | None) -> None:
    """Import an existing MLflow run's artifacts and metrics as a new Aether-Vault commit."""
    _run(area.IMPORT_RUN, contracts.ImportRun(run_id, tracking_uri, tag))
    click.secho(f"Imported MLflow run: {run_id}", fg="green")
    _whole_project("mlflow")


@click.command("import-pytorch")
@click.argument("checkpoint_path", type=click.Path(exists=True))
@click.option("--tag", default=None, help="Additional tag to attach to the imported commit.")
def import_pytorch(checkpoint_path: str, tag: str | None) -> None:
    """Backfill a pre-existing vanilla PyTorch checkpoint not captured live by AetherVaultCheckpointer."""
    _checkpoint("pytorch", "PyTorch", checkpoint_path, tag)

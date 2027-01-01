"""av migrate to — take a repository's work out again: into Git, DVC, files, a bucket, a model hub, MLflow or a registry."""
import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


@click.command("to")
@click.argument("kind", type=click.Choice(["git", "dvc", "filesystem", "s3", "azure", "gcs", "huggingface", "mlflow",
                                           "oci"]))
@click.argument("dest")
@click.option("--ref", default="HEAD", show_default=True, help="The version or history to write (not for git and dvc).")
@click.option("--overwrite", is_flag=True, help="Write into a destination that already holds something.")
@click.option("--dry-run", is_flag=True, help="Only say what would be written and what cannot be carried over.")
@click.option("--connection", default="", help="One of your `av connection` entries, for signing in.")
@click.option("--experiment", default="", help="MLflow experiment name. [default: the folder's name]")
@click.option("--allow-private", is_flag=True, help="Allow a destination on this computer or a private network.")
def migrate_to(kind, dest, ref, overwrite, dry_run, connection, experiment, allow_private):
    """Write this repository out again, for another tool. The repository is only read.

    DEST is a folder (git, dvc, filesystem), s3://, az:// or gs://NAME/PREFIX, a Hugging Face ORG/NAME, an MLflow
    tracking address, or HOST/NAME:TAG of a container registry. A new Hugging Face repository is private."""
    def note(not_carried: list[str]) -> None:
        if current_output_mode() != "json":
            click.echo("Not carried over: " + ", ".join(not_carried) + ".")

    request = contracts.WriteOut(str(ensure_repo()), kind, dest, ref, overwrite, dry_run, connection, experiment,
                                 allow_private)
    result = frame.run(area.WRITE_OUT, request, command="migrate to", note=note)
    if current_output_mode() == "json":
        emit_json(None, "migrate to", data={**result, "dry_run": dry_run})
    elif dry_run:
        click.echo(f"Would write {result['commits']} commit(s) to {dest}.")
    else:
        click.echo(_written(kind, result))


def _written(kind, result):
    where = result["destination"]
    if kind in ("git", "dvc"):
        extra = f"{result['data_files']} data file(s) in the DVC cache" if kind == "dvc" else \
            f"{result['large_files']} large file(s) through Git LFS"
        return (f"Written to {where}: {result['commits']} commit(s), {len(result['branches'])} branch(es), "
                f"{len(result['tags'])} tag(s), {extra}.")
    if kind == "huggingface":
        left = result["branches_left_out"] + result["tags_left_out"]
        return (f"Written to {result['repository']} (private): {result['commits']} commit(s), "
                f"{len(result['tags'])} tag(s)." + (f" Left out: {', '.join(left)}." if left else ""))
    if kind == "mlflow":
        return f"Written to experiment {result['experiment']}: {result['runs']} run(s), {result['files']} file(s)."
    return f"Written to {where}: {result['files']} file(s) of commit {result['commit'][:12]}."

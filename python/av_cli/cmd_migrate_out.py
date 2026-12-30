"""av migrate to — take a repository's work out again: into Git, DVC, files, a bucket, a model hub, MLflow or a registry."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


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
    from av_integrations.migration import engine, export, export_remote
    from av_plugin_sdk.context import Connection
    from av_plugin_sdk.errors import PluginError

    repo_root = ensure_repo()
    try:
        local = kind in export.LOCAL
        if local:
            planned = export.check(kind, repo_root, Path(dest), overwrite=overwrite)
        else:
            planned = export_remote.plan(kind, repo_root, dest, ref=ref)
        if current_output_mode() != "json":
            click.echo("Not carried over: " + ", ".join(planned["not_carried"]) + ".")
        if connection and kind not in ("huggingface", "oci"):
            raise export.MigrationError(f"a {kind} export signs in with that tool's own settings, not with --connection")
        signed = engine.signed_in(connection, dest, kind) if connection and not dry_run else None
        if allow_private and kind == "oci":
            signed = signed or Connection("", kind)
            signed = Connection(signed.name, kind, signed.url, signed.secret, {**signed.options, "allow_private": "true"})
        if dry_run:
            result = planned
        elif kind in ("git", "dvc"):
            result = export.to_git(repo_root, Path(dest), overwrite=overwrite, dvc=kind == "dvc")
        elif kind == "filesystem":
            result = export.to_filesystem(repo_root, Path(dest), ref=ref, overwrite=overwrite)
        elif kind == "huggingface":
            result = export_remote.to_huggingface(repo_root, dest, ref=ref, overwrite=overwrite,
                                                  token=signed.secret or None if signed else None)
        elif kind == "mlflow":
            result = export_remote.to_mlflow(repo_root, dest, experiment or repo_root.name, ref=ref,
                                             overwrite=overwrite)
        elif kind == "oci":
            result = export_remote.to_oci(repo_root, dest, ref=ref, overwrite=overwrite, connection=signed)
        else:
            result = export_remote.to_storage(kind, repo_root, dest, ref=ref, overwrite=overwrite,
                                              allow_private=allow_private)
    except (export.MigrationError, PluginError, ValueError, OSError) as exc:
        fail(None, "validation", str(exc), command="migrate to")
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

"""av storage — keep this workspace's files in your own S3 or Azure bucket."""
from __future__ import annotations

import os

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, ensure_repo, fail

from .. import area, contracts


def _secret(command: str, variable: str, label: str) -> str:
    """Keys come from the environment or a hidden prompt, never from the command line."""
    value = os.environ.get(variable)
    if value:
        return value
    if current_output_mode() == "json":
        fail(None, "validation", f"Set {variable}.", command=command)
    return click.prompt(label, hide_input=True)


def _run(operation, request=None, **hooks):
    return frame.run(operation, request or contracts.Nothing(), repo=ensure_repo, **hooks)


@click.group()
def storage() -> None:
    """Your own bucket for this workspace's files (Enterprise)."""


@storage.command(name="connect")
@click.argument("kind", type=click.Choice(["s3", "azure"]))
@click.option("--bucket", help="s3: the bucket.")
@click.option("--region", help="s3: the region.")
@click.option("--endpoint-url", help="s3: for Google, Hetzner, MinIO and other S3-compatible services.")
@click.option("--container", help="azure: the container.")
@click.option("--prefix", help="A folder inside the bucket or container.")
def storage_connect(kind, bucket, region, endpoint_url, container, prefix) -> None:
    """Connect a bucket. It is written to, read, listed and cleaned once before it is used."""
    command = "storage connect"
    if kind == "s3":
        config = {"bucket": bucket, "region": region, "endpoint_url": endpoint_url,
                  "access_key_id": _secret(command, "AV_STORAGE_ACCESS_KEY_ID", "Access key id"),
                  "secret_access_key": _secret(command, "AV_STORAGE_SECRET_ACCESS_KEY", "Secret access key")}
    else:
        config = {"container": container,
                  "connection_string": _secret(command, "AV_STORAGE_CONNECTION_STRING", "Connection string")}
    config["prefix"] = prefix
    data = _run(area.CONNECT_STORAGE, contracts.ConnectStorage(kind, config))
    output.finish(command, data, f"Connected. New uploads go to the {kind} bucket; move older files with `av storage migrate`.")


@storage.command(name="test")
def storage_test() -> None:
    """Check the connected bucket again."""
    output.finish("storage test", _run(area.TEST_STORAGE), "The bucket works.")


@storage.command(name="status")
def storage_status() -> None:
    """Where the files are."""
    data = _run(area.STORAGE_STATUS)
    backend = data["backend"]
    where = f"{backend['kind']} {backend.get('bucket') or backend.get('container')}" if backend else "none"
    output.finish("storage status", data, f"Bucket: {where}\nFiles: {data['objects']} "
          f"({data['on_disk']} on the registry's disk, {data['in_buckets']} in buckets)")


@storage.command(name="migrate")
@click.option("--to", "target", type=click.Choice(["bucket", "local"]), default="bucket", show_default=True)
@click.option("--keep-old", is_flag=True, help="Do not remove the old copy after the new one was checked.")
@click.option("--batch", default=50, show_default=True, type=click.IntRange(1, 500))
def storage_migrate(target: str, keep_old: bool, batch: int) -> None:
    """Move files, a batch at a time. Stop it any time and run it again to go on."""
    def progress(moved: int, left: int) -> None:
        if current_output_mode() != "json":
            click.echo(f"moved {moved}, {left} left")

    data = _run(area.MIGRATE_STORAGE, contracts.MigrateStorage(target, keep_old, batch), progress=progress)
    output.finish("storage migrate", data, f"Done: {data['moved']} moved.")


@storage.command(name="cold")
@click.option("--after", "days", type=click.IntRange(1, 3650), help="Days after which unneeded files go cold.")
@click.option("--off", is_flag=True)
def storage_cold(days: int | None, off: bool) -> None:
    """Move files no branch tip or tag needs to the bucket's cold class. Off by default."""
    if (days is None) == (not off):
        fail(None, "validation", "Give --after DAYS or --off.", command="storage cold")
    data = _run(area.COLD_STORAGE, contracts.ColdStorage(None if off else days))
    output.finish("storage cold", data, "Cold storage is off." if off else
          f"Files no tip or tag needs go cold after {days} days. Fetching one then takes some hours.")


@storage.command(name="disconnect")
def storage_disconnect() -> None:
    """Send new uploads to the registry's disk again; files in the bucket stay readable."""
    data = _run(area.DISCONNECT_STORAGE)
    output.finish("storage disconnect", data, f"Disconnected. {data['in_buckets']} file(s) are still in the bucket "
          "(`av storage migrate --to local` brings them back).")

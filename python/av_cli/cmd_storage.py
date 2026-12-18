"""av storage — keep this workspace's files in your own S3 or Azure bucket."""
from __future__ import annotations

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, fail
from . import admin_http


def _call(command: str, method: str, path: str, body: dict | None = None, missing: str = "No bucket is connected."):
    return admin_http.call(ensure_repo(), command, method, path, json_body=body, missing=missing)


def _done(command: str, data: dict, text: str) -> None:
    if current_output_mode() == "json":
        emit_json(None, command, data=data)
    else:
        click.echo(text)


def _secret(command: str, variable: str, label: str) -> str:
    """Keys come from the environment or a hidden prompt, never from the command line."""
    value = os.environ.get(variable)
    if value:
        return value
    if current_output_mode() == "json":
        fail(None, "validation", f"Set {variable}.", command=command)
    return click.prompt(label, hide_input=True)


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
    data = _call(command, "POST", "/api/storage/connect",
                 {"kind": kind, "config": {k: v for k, v in config.items() if v}})
    _done(command, data, f"Connected. New uploads go to the {kind} bucket; move older files with `av storage migrate`.")


@storage.command(name="test")
def storage_test() -> None:
    """Check the connected bucket again."""
    data = _call("storage test", "POST", "/api/storage/test", {})
    _done("storage test", data, "The bucket works.")


@storage.command(name="status")
def storage_status() -> None:
    """Where the files are."""
    data = _call("storage status", "GET", "/api/storage")
    backend = data["backend"]
    where = f"{backend['kind']} {backend.get('bucket') or backend.get('container')}" if backend else "none"
    _done("storage status", data, f"Bucket: {where}\nFiles: {data['objects']} "
          f"({data['on_disk']} on the registry's disk, {data['in_buckets']} in buckets)")


@storage.command(name="migrate")
@click.option("--to", "target", type=click.Choice(["bucket", "local"]), default="bucket", show_default=True)
@click.option("--keep-old", is_flag=True, help="Do not remove the old copy after the new one was checked.")
@click.option("--batch", default=50, show_default=True, type=click.IntRange(1, 500))
def storage_migrate(target: str, keep_old: bool, batch: int) -> None:
    """Move files, a batch at a time. Stop it any time and run it again to go on."""
    moved, failed = 0, []
    while True:
        data = _call("storage migrate", "POST", "/api/storage/migrate",
                     {"to": target, "keep_old": keep_old, "limit": batch, "skip": [f["hash"] for f in failed]})
        moved += data["moved"]
        failed += data["failed"]
        if current_output_mode() != "json":
            click.echo(f"moved {moved}, {data['remaining']} left")
        if data["remaining"] <= 0 or not (data["moved"] or data["failed"]):
            break
    if failed:
        fail(None, "validation", f"{len(failed)} file(s) could not be moved, first: {failed[0]['reason']}",
             command="storage migrate", data={"moved": moved, "failed": failed})
    _done("storage migrate", {"moved": moved, "failed": []}, f"Done: {moved} moved.")


@storage.command(name="cold")
@click.option("--after", "days", type=click.IntRange(1, 3650), help="Days after which unneeded files go cold.")
@click.option("--off", is_flag=True)
def storage_cold(days: int | None, off: bool) -> None:
    """Move files no branch tip or tag needs to the bucket's cold class. Off by default."""
    if (days is None) == (not off):
        fail(None, "validation", "Give --after DAYS or --off.", command="storage cold")
    data = _call("storage cold", "POST", "/api/storage/cold", {"after_days": None if off else days})
    _done("storage cold", data, "Cold storage is off." if off else
          f"Files no tip or tag needs go cold after {days} days. Fetching one then takes some hours.")


@storage.command(name="disconnect")
def storage_disconnect() -> None:
    """Send new uploads to the registry's disk again; files in the bucket stay readable."""
    data = _call("storage disconnect", "POST", "/api/storage/disconnect", {})
    _done("storage disconnect", data,
          f"Disconnected. {data['in_buckets']} file(s) are still in the bucket "
          "(`av storage migrate --to local` brings them back).")

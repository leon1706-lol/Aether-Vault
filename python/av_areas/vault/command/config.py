"""`av config` and `av file`: the repository's settings and the files that steer staging."""
import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts

#: setting -> what is said when it changed
SAID = {"lfs_threshold_mb": "Configured LFS threshold to {} MB", "remote_url": "Configured remote URL to {}",
        "project_name": "Configured project name to {}", "compression": "Turned object compression {}",
        "author": "Configured author to {}", "blocklists": "Turned block checksums {} for new commits"}
FIELDS = (("lfs_threshold_mb", "LFS threshold : {} MB"), ("remote_url", "Remote URL    : {}"),
          ("project_name", "Project name  : {}"), ("project_id", "Project ID    : {}"),
          ("compression", "Compression   : {}"), ("author", "Author        : {}"), ("blocklists", "Block lists   : {}"))


def _run(operation, request, command: str):
    return frame.run(operation, request, repo=ensure_repo, command=command)


@click.command()
@click.argument("value", type=int, required=False, default=None)
@click.option("--remote-url", default=None, help="Set the remote registry URL for this repo.")
@click.option("--name", "project_name", default=None, help="Rename this repo's project (display name only — does not change its project_id).")
@click.option("--compression", type=click.Choice(["on", "off"]), default=None,
              help="Compress large objects in this repo's local store on commit and fetch (default: off). "
                   "Existing objects are converted with `av gc --compress` / `--decompress`.")
@click.option("--author", default=None,
              help="Name recorded as the author of commits in this repo (AV_AUTHOR overrides it; default: anonymous).")
@click.option("--blocklists", type=click.Choice(["on", "off"]), default=None,
              help="Store 1 MiB block checksums for large files, so a part can be verified on its own (default: off).")
def config(value: int | None, remote_url: str | None, project_name: str | None, compression: str | None,
           author: str | None, blocklists: str | None) -> None:
    """Set the LFS threshold in MB, the remote registry URL, the project name and/or object compression.

    Run with no arguments to print the current configuration.
    """
    json_mode = current_output_mode() == "json"
    given = (value, remote_url, project_name, compression, author, blocklists)
    if all(one is None for one in given):
        data = _run(area.SHOW_SETTINGS, contracts.Nothing(), "config")
        if json_mode:
            emit_json(None, "config", data=data)
            return
        for name, line in FIELDS:
            click.echo(line.format(data[name] or "anonymous" if name == "author" else data[name]))
        return

    data = _run(area.CHANGE_SETTINGS, contracts.ChangeSettings(*given), "config")
    if json_mode:
        emit_json(None, "config", data=data)
        return
    for name, new in data["changed"].items():
        click.secho(SAID[name].format(new or "anonymous" if name == "author" else new), fg="green")
        if name == "compression":
            convert = "--compress" if new == "on" else "--decompress"
            click.echo(f"Objects already in the store are unchanged; convert them with `av gc {convert}`.")


@click.command()
@click.option("--avignore", "make_avignore", is_flag=True, default=False,
              help="Generate a .avignore template in the repo root.")
@click.option("--avattributes", "make_avattributes", is_flag=True, default=False,
              help="Generate a .avattributes template (per-path staging directives, "
                   "e.g. no-chunk / no-layer-split) in the repo root.")
def file(make_avignore: bool, make_avattributes: bool) -> None:
    """Generate scaffold files (.avignore, .avattributes) in the repo root.

    Each kind of generated file is its own flag, so more can be added later without
    restructuring this command.
    """
    data = _run(area.WRITE_TEMPLATES, contracts.WriteTemplates(make_avignore, make_avattributes), "file")
    if current_output_mode() == "json":
        emit_json(None, "file", data=data)
        return
    if not data["generated"]:
        click.secho(
            "Nothing to do — pass a flag, e.g. `av file --avignore` or `av file --avattributes`.",
            fg="yellow",
        )
        return
    root = ensure_repo()
    for name, done in data["generated"].items():
        if done == "written":
            click.secho(f"Wrote {root / f'.{name}'}", fg="green")
        else:
            click.secho(f".{name} already exists at {root / f'.{name}'} — not overwriting.", fg="yellow")

"""`av push`."""
import click

from av_cli import frame, output
from av_cli.core import compression_option, ensure_repo, fail

from .. import area, contracts


@click.command()
@compression_option
@click.argument("remote_arg", required=False, metavar="[REMOTE]")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to push to: a name from `av remote list` (default: origin).")
@click.option("--tags", "all_tags", is_flag=True, default=False,
              help="Also (re)queue every local tag for this push, not only the pending ones.")
def push(remote_name: str | None, all_tags: bool, remote_arg: str | None) -> None:
    """Retry pushing locally committed but not-yet-synced commits (and tags) to the registry."""
    ensure_repo()
    if remote_arg:
        if remote_name and remote_name != remote_arg:
            fail(None, "validation", "Name the registry once: `av push NAME`.", command="push")
        remote_name = remote_arg
    data = frame.run(area.PUSH, contracts.Push(remote_name, all_tags), repo=ensure_repo, command="push")
    remote = data["remote"]
    if output.finish("push", data):
        return
    if data["reachable"] is None:
        click.secho("Nothing pending — all commits are synced.", fg="green")
        return
    if data["reachable"] is False:
        click.secho(f"The registry is not reachable. {data['still_queued']} commit(s) stay queued on this computer; "
                    "run `av push` again when it is back.", fg="yellow")
        return
    if data["drained"]:
        click.secho(f"[OK] Pushed {data['drained']} commit(s) to {remote}", fg="green")
    if data["tags_pushed"]:
        click.secho(f"[OK] Pushed {data['tags_pushed']} tag(s) to {remote}", fg="green")
    for name in data["tag_conflicts"]:
        click.secho(f"  tag '{name}' already exists on the registry at another commit", fg="yellow")
    if data["still_queued"]:
        click.secho(f"  {data['still_queued']} commit(s) still pending", fg="yellow")
    if data["tags_queued"]:
        click.secho(f"  {data['tags_queued']} tag(s) still pending (their commit is not on the registry yet)", fg="yellow")
    if data.get("cloud", {}).get("still_queued"):
        click.secho(f"  {data['cloud']['still_queued']} commit(s) still waiting for the cloud", fg="yellow")

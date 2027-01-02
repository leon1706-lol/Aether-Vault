"""`av clone`."""
import click

from av_cli import frame
from av_cli.core import emit_json, output_is_json

from .. import area, contracts


@click.command("clone")
@click.argument("project")
@click.argument("directory", required=False)
@click.option("--remote-url", default=None, metavar="URL",
              help="Registry to clone from (default: $AV_REMOTE_URL, else http://localhost:8000).")
@click.option("--token", default=None, help="Access token for a Protected registry.")
@click.option("--remote", "remote_name", default="origin", metavar="NAME",
              help="Name to record the source registry under (default: origin; always the repo's remote_url too).")
@click.option("--compress/--no-compress", "compress", default=None,
              help="Turn object compression on or off for the cloned repository (default: off).")
def clone(project: str, directory: str | None, remote_url: str | None, token: str | None, remote_name: str,
          compress: bool | None) -> None:
    """Clone an existing project from a registry into a new directory. Downloads the
    project's full commit history and materializes the default branch's tip; the cloned
    repo inherits the source project's identity, so pushes from either copy land in the
    same project."""
    ctx = click.get_current_context(silent=True)
    request = contracts.Clone(project, directory, remote_url, token, remote_name, compress)
    data = frame.run(area.CLONE, request, command="clone")
    if output_is_json(ctx):
        emit_json(ctx, "clone", data=data)
        return
    click.secho(f"Cloned '{data['project_name']}' ({data['commits']} commit(s)) into {data['directory']}", fg="green")
    detail = f"  branch {data['branch']} @ [{data['tip'][:7]}]"
    if data["downloaded_objects"]:
        detail += f" — downloaded {data['downloaded_objects']} object(s)"
    click.echo(detail)

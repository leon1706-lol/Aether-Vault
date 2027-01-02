"""av graph: the code dependencies of the project as notes for Obsidian."""
import urllib.parse
import webbrowser

import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


@click.command()
@click.option("--update", is_flag=True, help="Regenerate and update the markdown vault.")
def graph(update: bool) -> None:
    """Generate or update a markdown vault of code dependencies for Obsidian."""
    json_mode = current_output_mode() == "json"

    def announce(folder) -> None:
        if not json_mode:
            click.echo(f"Generating graph vault at {folder}...")

    data = frame.run(area.CODE_GRAPH, contracts.CodeGraph(update), repo=ensure_repo, announce=announce)
    if data["generated"] and not json_mode:
        click.secho("Graph vault updated successfully.", fg="green")

    # JSON mode never launches Obsidian (a GUI app makes no sense for an agent invocation)
    # — it just reports the vault path so a caller can open/read it itself.
    if json_mode:
        emit_json(None, "graph", data=data)
        return

    if not update:
        click.secho(f"To visualize, open the following folder as a vault in Obsidian:\n  {data['vault_dir']}", fg="cyan")
        try:
            webbrowser.open(f"obsidian://open?path={urllib.parse.quote(data['vault_dir'])}")
            click.echo("Attempted to launch Obsidian.")
        except Exception:
            pass

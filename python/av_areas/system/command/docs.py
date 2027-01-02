"""av docs: keep the generated and derived numbers in the docs (counts, CLI reference, benchmark tables, version) current."""
import click

from av_cli import frame, output
from av_cli.core import current_output_mode, fail

from .. import area, contracts


@click.group()
def docs() -> None:
    """Docs maintenance (source checkout only)."""


@docs.command("sync")
@click.option("--check", is_flag=True, default=False, help="Write nothing; exit 15 (validation) when anything is stale.")
def docs_sync(check: bool) -> None:
    """Refresh every stale number in the docs from the repo (facts, CLI reference, benchmark tables)."""
    result = frame.run(area.SYNC_DOCS, contracts.SyncDocs(check), command="docs sync")
    if current_output_mode() == "json" and check and result["stale"]:
        fail(None, "validation", f"{len(result['stale'])} stale doc value(s): " + "; ".join(result["stale"][:5]),
             data=result)
    if output.finish("docs sync", result):
        return
    if check and result["stale"]:
        for line in result["stale"]:
            click.echo(line, err=True)
        fail(None, "validation", f"{len(result['stale'])} stale doc value(s); run `av docs sync`.", quiet_text=True)
    if result["changed"]:
        click.secho(f"Refreshed {len(result['changed'])} stale doc value(s):", fg="cyan")
        for line in result["changed"]:
            click.echo(f"  {line}")
    else:
        click.secho("Docs are current.", fg="green")

"""av docs: keep the generated and derived numbers in the docs (counts, CLI reference, benchmark tables, version) current."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


@click.group()
def docs() -> None:
    """Docs maintenance (source checkout only)."""


@docs.command("sync")
@click.option("--check", is_flag=True, default=False, help="Write nothing; exit 15 (validation) when anything is stale.")
def docs_sync(check: bool) -> None:
    """Refresh every stale number in the docs from the repo (facts, CLI reference, benchmark tables)."""
    from . import docs_sync as logic

    try:
        root = logic.find_root()
    except logic.NotACheckout as exc:
        fail(None, "validation", str(exc))
    result = logic.sync(root, write=not check)
    if current_output_mode() == "json":
        if check and result["stale"]:
            fail(None, "validation", f"{len(result['stale'])} stale doc value(s): " + "; ".join(result["stale"][:5]),
                 data=result)
        emit_json(None, "docs sync", data=result)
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

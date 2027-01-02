"""av handoff: write, publish and read the snapshot for the next agent."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, ensure_repo

from .. import area, contracts


def _run(operation, request, **hooks):
    return frame.run(operation, request, repo=ensure_repo, **hooks)


@click.group(invoke_without_command=True)
@click.option("--update", is_flag=True, help="Update the existing handoff.avh with the latest repo state.")
@click.option("--note", default=None, help="Freeform agent instruction text.")
@click.option("--instructions-file", type=click.Path(exists=True), default=None, help="Read agent instructions from a file.")
@click.option("--diff-weights", is_flag=True, help="Include a per-layer weight-diff against the parent commit.")
@click.option("--since", default=None, help="Diff weights/metrics against this commit hash instead of the direct parent.")
@click.option("--with-memory/--no-memory", default=True, show_default=True,
              help="Include the agent context-memory layer (notes + metric trend).")
@click.option("--publish", is_flag=True, default=False,
              help="v1.2.5: upload this .avh to the registry and link it to the active run, "
                   "so the WebUI run-detail view can render context-memory notes. OPT-IN "
                   "and explicit only — notes can hold private reasoning; nothing publishes "
                   "them without this flag. Requires an active run (av run start / AV_RUN_ID) "
                   "and a reachable registry.")
@click.pass_context
def handoff(ctx: click.Context, update: bool, note: str | None, instructions_file: str | None,
            diff_weights: bool, since: str | None, with_memory: bool, publish: bool) -> None:
    """Generate (or update) a .avh agent handoff snapshot and a Markdown log entry in Aether-Handoff/."""
    if ctx.invoked_subcommand is not None:
        return

    repo_root = ensure_repo()
    written = _run(area.WRITE_HANDOFF, contracts.WriteHandoff(update, note, instructions_file, diff_weights, since,
                                                             with_memory))
    # Guarded so --publish's JSON envelope (below) is the only thing on stdout in JSON mode.
    if current_output_mode() != "json":
        click.secho(f"Handoff snapshot written: {Path(written['avh_path']).relative_to(repo_root)}", fg="green")
        click.secho(f"Markdown log entry: {Path(written['markdown_path']).relative_to(repo_root)}", fg="cyan")

    if publish:
        _publish_avh(Path(written["avh_path"]))
    elif current_output_mode() == "json":
        emit_json(None, "handoff", data={**written, "published": False})


def _publish_avh(avh_path: Path) -> None:
    data = _run(area.PUBLISH_HANDOFF, contracts.PublishHandoff(str(avh_path)))
    if output.finish("handoff publish", data):
        return
    click.secho(f"Published: run {data['run_id'][:8]}… now points at .avh object {data['avh_object_id'][:16]}…",
                fg="green")


@handoff.command("init")
def handoff_init() -> None:
    """Create the Aether-Handoff/ folder structure without generating a snapshot."""
    data = _run(area.START_HANDOFF, contracts.Nothing())
    if output.finish("handoff init", data):
        return
    click.secho(f"{data['vault_dir']}/ initialized.", fg="green")


@handoff.command("log")
def handoff_log() -> None:
    """List all handoff snapshots in chronological order."""
    data = _run(area.LIST_HANDOFFS, contracts.Nothing())
    if current_output_mode() == "json":
        emit_json(None, "handoff log", data=data)
        return
    if not data["snapshots"]:
        click.secho("No handoff snapshots yet. Run `av handoff` first.", fg="yellow")
        return
    for stem in data["snapshots"]:
        click.echo(stem)


@handoff.command("show")
@click.argument("snapshot_id")
def handoff_show(snapshot_id: str) -> None:
    """Print a previously generated handoff Markdown note."""
    def in_words(refusal) -> None:
        if refusal.code == "validation" and current_output_mode() != "json":
            click.secho(refusal.message, fg="red")
            raise SystemExit(0)

    data = frame.run(area.SHOW_HANDOFF, contracts.OneSnapshot(snapshot_id), repo=ensure_repo,
                     command="handoff show", before_refusal=in_words)
    if current_output_mode() == "json":
        emit_json(None, "handoff show", data=data)
        return
    click.echo(data["content"])

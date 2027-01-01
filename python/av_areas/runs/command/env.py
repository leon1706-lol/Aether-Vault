"""`av env snapshot` and `av env replay` (also `av replay`): options in, the recipe out. The work is in
`service/env.py`."""
import pathlib

import click

from av_engine.envsnapshot import env_snapshot_id
from av_engine.fsutil import atomic_write_text

from av_cli import frame, output
from av_cli.core import current_output_mode, emit_json, ensure_repo, fail

from .. import area, contracts
# Code written for 1.16 imports these from here.
from ..service.env import fetch_snapshot_by_id, render_recipe, resolve_replay_target  # noqa: F401

# The CUDA base tags this project's CI/Docker images actually build against (see development/infrastructure.md).
_VALIDATED_CUDA_TAGS = {"12.1.0", "12.1.1", "12.4.1", "12.6.2", "12.8.0"}


@click.group()
def env() -> None:
    """Environment snapshots and replay recipes for runs/commits."""


@env.command()
@click.option("--full", is_flag=True, default=False, help="Include a full pip freeze.")
def snapshot(full: bool) -> None:
    """Capture the current environment into the repo (.av/env_snapshot.json + CAS)."""
    data = frame.run(area.SNAPSHOT, contracts.SnapshotEnv(full=full), ensure_repo())
    if output.finish("env snapshot", data):
        return
    click.secho(f"Snapshot written ({len(data['pins'])} curated pins"
                f"{', full freeze' if data['full'] else ''}).", fg="green")
    click.secho(f"  id: {data['id'][:16]}…  (uploaded with your next push)"
                + ("  · linked to the active run" if data["linked_to_active_run"] else ""), fg="cyan")


def _confirm(count: int, place: str) -> bool:
    click.secho(f"About to run {count} pip install command(s) into {place}. Continue? [y/N]", fg="yellow", nl=False)
    if input().strip().lower() in ("y", "yes"):
        return True
    click.secho("Aborted — nothing executed.", fg="yellow")
    return False


def _print_checked(rows: list, colored_by_status: bool) -> None:
    for row in rows:
        color = "green" if not colored_by_status or row["status"] == "resolvable" else "red"
        suffix = f"  ({row['detail']})" if colored_by_status and row.get("detail") else ""
        click.secho(f"  [{row['status']}] {row['pin']}{suffix}", fg=color)


@env.command()
@click.argument("target", required=False, default=None)
@click.option("--dockerfile", is_flag=True, default=False, help="Emit a Dockerfile draft.")
@click.option("--cuda", "cuda_tag", default=None, metavar="TAG",
              help="With --dockerfile: nvidia/cuda:<TAG>-runtime-ubuntu22.04 base instead of python:slim.")
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write the recipe/Dockerfile to this file (atomically) instead of stdout.")
@click.option("--validate", "validate_mode", is_flag=True, default=False,
              help="Resolve every pin against PyPI WITHOUT installing; exit 15 if any pin fails.")
@click.option("--execute", "execute_mode", is_flag=True, default=False,
              help="Install the recipe's pins after showing it (asks first unless -y).")
@click.option("--target-venv", "target_venv", default=None, metavar="PATH",
              help="With --execute: create (if absent) and install into this venv instead "
                   "of the default .av/replay-venv/<snapshot>/.")
@click.option("--conda-env", "conda_env", default=None, metavar="NAME",
              help="With --execute: install into this conda environment via `conda run -n NAME`.")
@click.option("--into-current", "into_current", is_flag=True, default=False,
              help="With --execute: install into the interpreter running `av` itself, "
                   "instead of the default clean .av/replay-venv/<snapshot>/. Explicit "
                   "opt-out of the default isolation — mutates your current environment.")
@click.option("-y", "--yes", is_flag=True, default=False, help="Skip the execute confirmation.")
def replay(target: str | None, dockerfile: bool, cuda_tag: str | None, out_path: str | None,
          validate_mode: bool, execute_mode: bool, target_venv: str | None,
          conda_env: str | None, into_current: bool, yes: bool) -> None:
    """Print (or execute) the reproduction recipe for TARGET (a run id, commit hash, or
    snapshot id) — or the latest local snapshot when omitted. Also reachable as the
    top-level `av replay <target>` alias; TARGET resolution loads the snapshot from the
    local CAS or the registry, so any clone can reproduce it without the authoring machine."""
    if cuda_tag and not dockerfile:
        fail(None, "validation", "--cuda only applies together with --dockerfile.")
    if cuda_tag and cuda_tag not in _VALIDATED_CUDA_TAGS and current_output_mode() != "json":
        click.secho(
            f"[WARN] '{cuda_tag}' is not one of the validated CUDA base tags "
            f"({', '.join(sorted(_VALIDATED_CUDA_TAGS))}) — the Dockerfile will still be "
            "generated, but this combination hasn't been built/tested (see "
            "development/infrastructure.md).",
            fg="yellow",
        )
    isolation_flags = [f for f, v in (("--target-venv", target_venv), ("--conda-env", conda_env),
                                      ("--into-current", into_current)) if v]
    if len(isolation_flags) > 1:
        fail(None, "validation", f"{' and '.join(isolation_flags)} are mutually exclusive.")

    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"
    request = contracts.ReplayRecipe(target=target, dockerfile=dockerfile, cuda_tag=cuda_tag, validate=validate_mode)
    def show_checked(refusal) -> None:
        if not json_mode:
            _print_checked(refusal.data.get("validation", []), colored_by_status=True)

    found = frame.run(area.REPLAY, request, repo_root, before_refusal=show_checked)
    recipe, snap, source = found["recipe"], found["snapshot"], found["source"]

    if out_path:
        atomic_write_text(pathlib.Path(out_path), recipe)
    elif not json_mode:
        if source != "local":
            click.secho(f"# snapshot {source}", fg="cyan")
        click.echo(recipe)
        _print_checked(found.get("validation", []), colored_by_status=False)

    done = {"executed": False, "execute_target": None}
    if execute_mode:
        pins = snap.get("freeze") or [f"{k}=={v}" for k, v in (snap.get("pins") or {}).items()]
        install = contracts.InstallRecipe(pins=tuple(pins), snapshot_id=env_snapshot_id(snap), target_venv=target_venv,
                                          conda_env=conda_env, into_current=into_current)
        ask = None if yes or json_mode else _confirm
        done = frame.run(area.INSTALL, install, repo_root, confirm=ask, say=lambda text: click.secho(text, fg="cyan"))
        if not done["executed"]:
            return
        if not json_mode:
            click.secho(f"Environment reproduced into {done['execute_target']}.", fg="green")

    if json_mode:
        data = {"recipe": recipe, "snapshot": snap, "source": source, "executed": done["executed"],
                "execute_target": done["execute_target"], "out_path": out_path}
        if validate_mode:
            data["validation"] = found["validation"]
        emit_json(None, "env replay", data=data)

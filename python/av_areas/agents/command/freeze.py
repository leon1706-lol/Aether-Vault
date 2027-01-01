"""av freeze, the project's kill switch, and av incident. A freeze blocks promotions and self-edits, never ordinary
commits; `av improver rollback` and `av freeze off` always work."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo
from av_cli.frame import freeze_guard  # noqa: F401 - the name of 1.16
from av_engine.freeze import project_frozen  # noqa: F401 - the name of 1.16

from .. import area, contracts


def _run(operation, request, **hooks):
    return frame.run(operation, request, repo=ensure_repo, **hooks)


@click.group(invoke_without_command=True)
@click.pass_context
def freeze(ctx) -> None:
    """Global per-project kill-switch: freeze to stop all writes except rollback."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(freeze_status)


@freeze.command("status")
def freeze_status() -> None:
    """Show whether this project is frozen."""
    found = _run(area.FREEZE_STATUS, contracts.Nothing())
    if output.finish("freeze status", found):
        return
    if found["frozen"]:
        click.secho(f"FROZEN — {found['reason'] or 'no reason given'}", fg="red", bold=True)
    else:
        click.secho("Not frozen.", fg="green")


@freeze.command("on")
@click.option("--reason", default=None, help="Why the project is being frozen.")
def freeze_on(reason: str | None) -> None:
    """Freeze the project: only reads and rollback remain permitted."""
    body = _run(area.SET_FREEZE, contracts.SetFreeze(True, reason))
    if output.finish("freeze on", body):
        return
    click.secho(f"Project frozen{f' ({reason})' if reason else ''}.", fg="red", bold=True)


@freeze.command("off")
def freeze_off() -> None:
    """Unfreeze the project."""
    body = _run(area.SET_FREEZE, contracts.SetFreeze(False))
    if output.finish("freeze off", body):
        return
    click.secho("Project unfrozen.", fg="green")


def _move_branch(repo_root, rev: str):
    from av_cli.cmd_rev import move_branch_to

    return move_branch_to(repo_root, rev, "mixed", False)


@click.command("incident")
@click.argument("action", type=click.Choice(["rollback"]))
@click.option("--reason", default="incident rollback", show_default=True)
@click.option("--all", "everything", is_flag=True, default=False,
              help="Also return the policy pack to the previous one, and the branch to --model-to.")
@click.option("--model-to", default=None, metavar="REV",
              help="With --all: move the current branch (the model ref) back to REV (index reset, files untouched).")
def incident(action: str, reason: str, everything: bool, model_to: str | None) -> None:
    """`av incident rollback` — freeze, then roll back the active improver in one command.

    With `--all` the same call also re-publishes the previous policy pack and, given `--model-to`, moves the branch back
    to a known-good commit; the project stays frozen until `av freeze off`."""
    done = _run(area.INCIDENT, contracts.Incident(reason, everything, model_to), move_branch=_move_branch)
    if output.finish("incident rollback", done):
        return
    click.secho(f"Rolled back — active improver version is now {done['rollback']['active_improver_id']}", fg="green")
    if not everything:
        return
    pack, model = done["policy_pack"], done["model"]
    click.echo(f"Policy pack: {pack['restored_from'][:8]} restored" if pack["rolled_back"]
               else f"Policy pack: {pack['reason']}")
    if model:
        click.echo(f"Model ref: {model['branch']} {(model['from'] or '')[:7] or '(empty)'} -> {model['to'][:7]}")

"""`av pull`."""
import click

from av_cli import frame
from av_cli.core import compression_option, emit_json, ensure_repo, output_is_json

from .. import area, contracts


def _explain(refusal) -> bool:
    """Says what is in the way before the exit; True when it did, so the one-line error is left out."""
    data = refusal.data or {}
    if output_is_json(click.get_current_context(silent=True)):
        return False
    if data.get("reason") == "diverged":
        local_tip, remote_tip = data["local_tip"], data["remote_tip"]
        click.secho(
            f"Local and remote '{data['branch']}' have diverged.\n"
            f"The remote tip [{remote_tip[:7]}] and its history are now local — resolve with:\n"
            f"  av merge {remote_tip[:7]}",
            fg="yellow",
        )
        local_run, remote_run = data["local_run_id"], data["remote_run_id"]
        if local_run or remote_run:
            fmt = lambda rid: f"run:{rid[:8]}…" if rid else "(no run)"
            click.echo(f"  local  tip [{local_tip[:7]}] belongs to {fmt(local_run)}")
            click.echo(f"  remote tip [{remote_tip[:7]}] belongs to {fmt(remote_run)}")
        return True
    if "dirty" in data:
        click.secho("Error: You have uncommitted changes that would be overwritten by pull:", fg="red")
        for d in data["dirty"]:
            click.echo(f"  {d}")
        click.secho("Commit them (or use --force to discard), then pull again.", fg="yellow")
        return True
    return False


@click.command()
@compression_option
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to pull from: a name from `av remote list` (default: origin).")
def pull(force: bool, remote_name: str | None) -> None:
    """Fetch the current branch from the registry and fast-forward onto it.

    Pull is deliberately fast-forward-only: when local and remote histories have diverged
    it refuses instead of guessing a merge — the fetched commits are stored locally first,
    so `av merge <remote-tip>` resolves it explicitly.
    """
    ctx = click.get_current_context(silent=True)
    data = frame.run(area.PULL, contracts.Pull(force, remote_name), repo=ensure_repo, command="pull",
                     before_refusal=_explain)
    if output_is_json(ctx):
        emit_json(ctx, "pull", data=data)
        return
    if data.get("reason") == "no_remote_branch":
        click.secho(f"No remote branch '{data['branch']}' on the registry — nothing to pull.", fg="yellow")
        return
    if data.get("reason") == "up_to_date":
        click.secho("Already up to date.")
        return
    click.secho(
        f"Fast-forwarded {data['branch']}: {(data['from'] or '')[:7] or '(empty)'} → {data['to'][:7]} "
        f"({data['new_commits']} new commit(s))",
        fg="green",
    )

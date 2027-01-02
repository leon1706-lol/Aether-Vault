"""`av add`, `av rm`, `av unstage` and `av status`.

`add` and `status` are run far more often than anything else, so they call the service directly; their operations hold
no right, plan or policy check (a test keeps it so)."""
import click

from av_cli import output
from av_cli.core import current_output_mode, emit_json, ensure_repo, fail
from av_core.errors import AVError

from ..service import staging


def _run(name: str, request: str, arguments: tuple):
    """Runs the operation `area.<name>`; imported here, not at the top, so that `add` and `status` do not pay for it."""
    from av_cli import frame

    from .. import area, contracts

    return frame.run(getattr(area, name), getattr(contracts, request)(*arguments), repo=ensure_repo,
                     command="rm" if request == "Remove" else request.lower())


@click.command()
@click.argument("paths", nargs=-1, type=click.Path(exists=True))
@click.option("--threads", type=int, default=None,
              help="Worker threads for hashing/staging multiple files (default: auto, "
                   "sized to CPU count; also settable via AV_THREADS or .av/config "
                   "\"threads\"). 1 forces the old single-threaded code path.")
def add(paths: tuple, threads: int | None) -> None:
    """Add files (or directories) to the staging index."""
    try:
        data = staging.add_files(ensure_repo(), paths, threads)
    except AVError as exc:
        fail(None, exc.code, exc.message, command="add", data=exc.data or None)
    if current_output_mode() == "json":
        emit_json(None, "add", data=data)


@click.command()
@click.option("--cached", is_flag=True, default=False, help="Stop tracking only; keep the file on disk.")
@click.option("--force", is_flag=True, help="Delete files even when their content is in no commit (it is lost).")
@click.argument("paths", nargs=-1, required=True)
def rm(paths: tuple, cached: bool, force: bool) -> None:
    """Stop tracking PATHS and delete them; the next commit records the deletion.

    A file already gone from disk is accepted, so a pruned path can leave the tree. Directories
    remove every tracked path below them. Nothing changes unless every PATH matches.
    """
    data = _run("REMOVE", "Remove", (paths, cached, force))
    if output.finish("rm", data):
        return
    click.secho(f"Removed {data['count']} file(s) from tracking; commit to record it.", fg="green")


@click.command()
@click.argument("paths", nargs=-1)
def unstage(paths: tuple) -> None:
    """Unstage files staged by `av add`, without touching the working tree.

    Reverts each staged index entry back to its last-committed state (so it correctly shows up
    as "modified" again, or as untracked if it was never committed) — like `git reset` / `git
    restore --staged`, this only ever touches the index, never the working-tree files.
    """
    data = _run("UNSTAGE", "Unstage", (paths,))
    if current_output_mode() == "json":
        emit_json(None, "unstage", data=data)
        return
    if "reason" in data:
        click.secho("Nothing staged to unstage" if data["reason"] == "nothing_staged" else "None of the given paths are staged",
                    fg="yellow")
        return
    click.secho(f"Unstaged {len(data['unstaged'])} file(s):", fg="green")
    for rel_path in data["unstaged"]:
        click.echo(f"  {rel_path}")


@click.command()
def status() -> None:
    """Show the working tree status."""
    data = staging.status_of(ensure_repo())
    if output.finish("status", data):
        return

    branch, merging, removed = data["branch"], data.get("merging"), data["removed"]
    staged, modified, deleted, untracked = (data[key] for key in ("staged", "modified", "deleted", "untracked"))
    click.secho(f"On branch {branch}\n", bold=True)
    if merging:
        rest = (f"still conflicting: {', '.join(merging['unresolved'])}." if merging["unresolved"]
                else "every conflict is resolved.")
        click.secho(f"Merging {merging['target']}: {rest} `av merge --continue` or `av merge --abort`.\n", fg="yellow")

    if staged or removed:
        click.secho("Changes to be committed:", fg="green")
        for f in staged:
            click.echo(f"  staged:   {f}")
        for f in removed:
            click.echo(f"  removed:  {f}")
        click.echo("")
    if modified:
        click.secho("Changes not staged for commit:", fg="yellow")
        for f in modified:
            click.echo(f"  modified: {f}")
        click.echo("")
    if deleted:
        click.secho("Deleted files:", fg="red")
        for f in deleted:
            click.echo(f"  deleted:  {f}")
        click.echo("")
    if untracked:
        click.secho("Untracked files:", fg="red")
        for f in untracked:
            click.echo(f"  {f}")
        click.echo("")

    if not (staged or modified or deleted or untracked or removed):
        click.secho("Nothing to commit, working tree clean", fg="green")

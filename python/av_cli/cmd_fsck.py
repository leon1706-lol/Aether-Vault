"""av fsck — verify the local repository."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import configured_remote, current_output_mode, emit_json, fail


@click.command()
@click.option("--quick", is_flag=True, help="Check that objects exist without rehashing their content.")
def fsck(quick: bool) -> None:
    """Verify local objects, commits, branches and tags. Exit 26 when something is damaged or missing."""
    from av_engine.integrity import check

    repo_root = ensure_repo()
    report = check(repo_root, quick=quick, has_remote=configured_remote(load_config(repo_root)) is not None)
    problems = report["corrupt"] + report["missing"]
    message = f"{len(report['corrupt'])} damaged and {len(report['missing'])} missing item(s)."
    if current_output_mode() == "json":
        if problems:
            fail(None, "integrity_failed", message, data=report)
        emit_json(None, "fsck", data=report)
        return
    checked = report["checked"]
    click.echo(f"Checked {checked['objects']} object(s), {checked['commits']} commit(s), {checked['refs']} ref(s).")
    for item in problems:
        click.secho(f"  {item['kind']} {item['id'][:12]}: {item['detail']}", fg="red")
    lists = report["lists"]
    if lists["missing"] or lists["invalid"]:
        click.echo(f"{len(lists['missing'])} checksum list(s) missing and {len(lists['invalid'])} not matching their data; "
                   "they are only hints and can be rebuilt by adding the file again.")
    if report["remote_only"]:
        click.echo(f"{len(report['remote_only'])} item(s) are on the remote only (fetched on demand).")
    if report["unverified_commits"]:
        click.echo(f"{report['unverified_commits']} fetched commit(s) carry no original payload to rehash.")
    if problems:
        click.echo("To repair: delete the damaged file under .av/objects, then fetch it from your remote "
                   "(`av fetch --all`) or restore a copy of the original file and `av add` it again.")
        fail(None, "integrity_failed", message)
    click.secho("[OK] The repository is sound.", fg="green")

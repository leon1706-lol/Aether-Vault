"""`av update`: a newer release of av itself, or of the local backend's images."""
import click

from av_cli import __version__, frame
from av_cli import main as _root
from av_cli.core import emit_json, fail
from av_core.outputmode import current_output_mode

from .. import area, contracts


def _run(operation, request=None):
    from av_cli import update_check

    return frame.run(operation, request or contracts.Nothing(), command="update", updates=update_check)


@click.command()
@click.option("--check", "check_only", is_flag=True, default=False, help="Only report; don't prompt to upgrade.")
@click.option("--list-versions", "list_versions_flag", is_flag=True, default=False, help="List every published version.")
@click.option("--enable-auto-update", is_flag=True, default=False, help="Keep av, the desktop app and a running local engine up to date.")
@click.option("--disable-auto-update", is_flag=True, default=False, help="Turn off silent auto-update.")
@click.option("--docker", "docker_flag", is_flag=True, default=False,
              help="Pull the latest local Docker backend image and restart it if it changed. "
                   "Separate from the CLI update above — never bundled into plain `av update`.")
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip the restart confirmation prompt (used with --docker).")
def update(check_only: bool, list_versions_flag: bool, enable_auto_update: bool, disable_auto_update: bool,
           docker_flag: bool, yes: bool) -> None:
    """Check for, and optionally install, the latest aether-vault release."""
    from av_cli import update_check

    json_mode = current_output_mode() == "json"
    # Every confirm() below defaults to True and only prompts when not already answered --
    # requiring --yes in JSON mode makes the "no prompt in JSON mode" guarantee explicit.
    if json_mode and docker_flag and not yes:
        fail(None, "validation",
             "av update --docker --output json requires --yes (no interactive confirm in "
             "JSON mode).", command="update")

    if docker_flag:
        _update_backend(json_mode, yes)
        return

    if enable_auto_update or disable_auto_update:
        done = _run(area.SET_AUTO_UPDATE, contracts.AutoUpdate(bool(enable_auto_update)))
        if json_mode:
            emit_json(None, "update", data=done)
            return
        click.secho(f"Auto-update {'enabled' if enable_auto_update else 'disabled'}.", fg="green")
        return

    if list_versions_flag:
        versions = _run(area.LIST_RELEASES)["versions"]
        if versions is None:
            if json_mode:
                fail(None, "unreachable_queued", "Could not reach PyPI to list versions.",
                     command="update")
            click.secho("Could not reach PyPI to list versions.", fg="red")
            return
        if json_mode:
            emit_json(None, "update", data={"versions": versions, "installed": __version__})
            return
        for v in versions:
            marker = " (installed)" if v == __version__ else ""
            click.echo(f"{v}{marker}")
        click.echo(f"\nRun `pip install {update_check.package_name()}==<version>` to switch.")
        return

    result = _run(area.CHECK_UPDATE)["found"]
    if result is None:
        if json_mode:
            fail(None, "unreachable_queued", "Could not reach PyPI to check for updates.",
                 command="update")
        click.secho("Could not reach PyPI to check for updates.", fg="red")
        return
    if not result.is_outdated:
        if json_mode:
            emit_json(None, "update", data={"current": result.current, "is_outdated": False})
            return
        click.secho(f"{update_check.package_name()} {result.current} is up to date.", fg="green")
        return

    if not json_mode:
        click.secho(f"{update_check.package_name()} {result.current} → {result.latest} available.", fg="yellow")
    if check_only:
        if json_mode:
            emit_json(None, "update", data={"current": result.current, "latest": result.latest,
                                            "is_outdated": True, "upgraded": False})
            return
        return

    if json_mode and not yes:
        fail(None, "validation",
             "av update --output json requires --yes to actually upgrade (pass --check "
             "instead to only report).", command="update")

    if yes or (not json_mode and click.confirm("Upgrade now?", default=True)):
        _run(area.UPGRADE_PACKAGE)
        if json_mode:
            emit_json(None, "update", data={"current": result.current, "latest": result.latest,
                                            "is_outdated": True, "upgraded": True})
    elif json_mode:  # pragma: no cover - unreachable: json mode without --yes already failed above
        emit_json(None, "update", data={"current": result.current, "latest": result.latest,
                                        "is_outdated": True, "upgraded": False})


def _update_backend(json_mode: bool, yes: bool) -> None:
    from av_cli import docker_runtime  # noqa: F401 - plugs the terminal into the Docker service

    source_root = _root._find_source_root()
    result = _run(area.CHECK_BACKEND_UPDATE, contracts.BackendSource(source_root))["result"]
    if not result.checked:
        if json_mode:
            emit_json(None, "update", data={"docker_checked": False, "message": result.message})
            return
        click.secho(result.message, fg="yellow")
        return
    if not json_mode:
        click.secho(result.message, fg="green" if not result.updated else "yellow")
    if not result.updated:
        if json_mode:
            emit_json(None, "update", data={"docker_checked": True, "docker_updated": False,
                                            "message": result.message})
        return

    if yes or (not json_mode and click.confirm("Restart the local backend now to apply it?", default=True)):
        _run(area.RESTART_UPDATED_BACKEND, contracts.BackendRestart(source_root, list(result.old_image_ids)))
        if json_mode:
            emit_json(None, "update", data={"docker_checked": True, "docker_updated": True,
                                            "restarted": True})
            return
        click.secho("Local backend restarted and old images cleaned up.", fg="green")
    elif json_mode:  # pragma: no cover - unreachable: json mode requires --yes, so the declined-confirm branch is human-only
        emit_json(None, "update", data={"docker_checked": True, "docker_updated": True,
                                        "restarted": False})

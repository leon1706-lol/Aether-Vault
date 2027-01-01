"""av upgrade — moving a repository's owner from AV Lite to AV Main. No repository is ever converted."""
from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, save_config
from av_engine import repoformat
from av_engine import editions
from .cmd_edition import install_main, store_setting


def report(repo_root) -> dict:
    from av_engine.integrity import check

    config = load_config(repo_root)
    problem = repoformat.problem(config)
    found = repoformat.features(repo_root)
    objects = check(repo_root, quick=True, has_remote=bool(config.get("remote_url")))
    return {"edition": editions.current(), "main_installed": editions.main_installed(),
            "format": config.get("format", 1), "format_stamped": "format" in config,
            "readable": True, "writable": problem is None, "problem": problem, "features": found,
            "needs_main": [f["name"] for f in found if f["edition"] == "main"],
            "objects_present": not objects["missing"], "conversion_needed": False}


@click.group()
def upgrade() -> None:
    """Check or apply the step from AV Lite to AV Main. History, branches, tags and project identity stay as they are."""


@upgrade.command("check")
def upgrade_check() -> None:
    """Report the edition, the repository format and which of its data needs AV Main. Changes nothing."""
    data = report(ensure_repo())
    if current_output_mode() == "json":
        emit_json(None, "upgrade check", data=data)
        return
    click.echo(f"Edition: AV {data['edition'].capitalize()} (AV Main {'installed' if data['main_installed'] else 'not installed'})")
    click.echo(f"Repository format: {data['format']} ({'writable' if data['writable'] else data['problem']})")
    for feature in data["features"]:
        click.echo(f"  {feature['name']}: {feature['where']} ({feature['edition']})")
    click.echo(f"Local objects: {'all present' if data['objects_present'] else 'some are missing, see `av fsck`'}")
    click.echo("No repository conversion needed.")


@upgrade.command("apply")
@click.option("--yes", is_flag=True, help="Install AV Main without asking.")
def upgrade_apply(yes: bool) -> None:
    """Install AV Main if needed and record the repository format. Never rewrites commits, objects or refs."""
    repo_root = ensure_repo()
    changes = []
    if not editions.main_installed():
        install_main(yes, "upgrade apply")
        changes.append("installed AV Main")
    if editions.current() != "main":
        store_setting("main")
        changes.append("selected AV Main")
    config = load_config(repo_root)
    if "format" not in config:
        config["format"] = repoformat.REPO_FORMAT
        save_config(repo_root, config)
        changes.append("recorded the repository format")
    if current_output_mode() == "json":
        emit_json(None, "upgrade apply", data={"changes": changes, "conversion_needed": False})
        return
    for change in changes:
        click.echo(f"- {change}")
    click.echo("No repository conversion needed." if changes else "Nothing to change.")

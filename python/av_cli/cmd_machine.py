"""`av migrate` and `av hardware` (V1.8.0): move this project to a new developer machine and
check what that machine can do. Logic lives in `machine.py` / `perfprofile.py`; this module
only parses flags and renders. See docs/getting-started/new-machine.md."""
import json

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import EditionGroup, current_output_mode, emit_json


def _json() -> bool:
    return current_output_mode() == "json"


def _human(size: float) -> str:
    return f"{size / (1 << 30):.2f} GB"


def _git_toplevel() -> Path:
    from .machine import run_capture

    code, out = run_capture(["git", "rev-parse", "--show-toplevel"], cwd=Path.cwd())
    if code != 0 or not out.strip():
        fail(None, "validation", "not inside a git repository: run this from the project checkout")
    return Path(out.strip())


class _MigrateGroup(EditionGroup):
    """`av migrate PATH_OR_URL`: a word that is no subcommand but a path or an address is a source."""

    accepts_shorthand = True

    def resolve_command(self, ctx, args):
        if args and self.get_command(ctx, args[0]) is None and (
                "://" in args[0] or ":" in args[0][:12] or Path(args[0]).exists()):
            args = ["guided", *args]
        return super().resolve_command(ctx, args)


@click.group(cls=_MigrateGroup)
def migrate() -> None:
    """Bring a project from another tool (`av migrate PATH_OR_URL`), or carry one to a new machine."""


@migrate.command("export")
@click.option("--dest", required=True, type=click.Path(file_okay=False), help="Drive or folder to write av-transfer/ into.")
@click.option("--include-secrets", is_flag=True, help="Also copy .env, keys and the login session (leave them out by default).")
@click.option("--no-claude", is_flag=True, help="Skip Claude Code's memory and plans for this project.")
@click.option("--only", multiple=True, help="Copy only paths under this prefix (repeatable).")
@click.option("--allow-dirty", is_flag=True, help="Export despite uncommitted changes, copying the modified files too.")
@click.option("--registry-backup", is_flag=True, help="Also run `av admin backup create` against the compose containers (needs Docker).")
@click.option("--dry-run", is_flag=True, help="List what would be copied; write nothing.")
def migrate_export(dest, include_secrets, no_claude, only, allow_dirty, registry_backup, dry_run) -> None:
    """Copy everything git does not carry (ignored state, user config, Claude memory) plus a git bundle, with a sha256
    manifest. To bring in a project from another tool, use `av migrate PATH`."""
    from . import machine

    root = _git_toplevel()
    try:
        result = machine.export_transfer(
            root, Path(dest), include_secrets=include_secrets, only=only, allow_dirty=allow_dirty,
            include_claude=not no_claude, registry_backup=registry_backup, dry_run=dry_run,
            log=lambda line: click.echo(line, err=True) if not _json() else None)
    except machine.TransferError as error:
        fail(None, "validation", str(error))
    if _json():
        emit_json(None, "migrate export", data=result)
        return
    verb = "would copy" if result["dry_run"] else "copied"
    click.echo(f"{verb} {result['files']} files, {_human(result['bytes'])} to {result['dest']}"
               + (f" ({result['filesystem']})" if result["filesystem"] else ""))
    for name, row in sorted(result["by_folder"].items(), key=lambda item: -item[1]["bytes"]):
        click.echo(f"  {name:<30}{row['files']:>8} files {_human(row['bytes']):>12}")
    for name in result["secrets_skipped"]:
        click.echo(f"copy by hand (secrets): {name}")
    for warning in result["warnings"]:
        click.secho(f"warning: {warning}", fg="yellow")
    if result["registry"]:
        click.echo(f"registry: {result['registry']['detail']}")


@migrate.command("import")
@click.option("--source", required=True, type=click.Path(exists=True, file_okay=False), help="The drive or its av-transfer folder.")
@click.option("--repo", default=None, type=click.Path(file_okay=False), help="Project folder to restore into (default: the current directory).")
@click.option("--home", default=None, type=click.Path(file_okay=False), help="User home to restore ~/.aether-vault and ~/.claude into (default: yours).")
@click.option("--yes", is_flag=True, help="Overwrite existing files that differ from the transfer's.")
@click.option("--dry-run", is_flag=True, help="Check the manifest and report conflicts; write nothing.")
def migrate_import(source, repo, home, yes, dry_run) -> None:
    """Verify every file's sha256, then place repo files, user config and Claude memory (remapped to this path)."""
    from . import machine

    try:
        result = machine.import_transfer(Path(source), Path(repo) if repo else Path.cwd(),
                                         home=Path(home) if home else None, yes=yes, dry_run=dry_run)
    except machine.TransferError as error:
        fail(None, "validation", str(error))
    if _json():
        emit_json(None, "migrate import", data=result)
        return
    if result["dry_run"]:
        click.echo(f"would write {result['targets']} files ({len(result['conflicts'])} differ from the transfer's)")
        return
    click.echo(f"wrote {result['written']}, left {result['skipped']} identical files; "
               f"Claude memory is under project key {result['claude_key']}")
    click.echo("next: av migrate verify --manifest <transfer>/manifest.json, av doctor, av hardware verify")


def _verify_references(migration_id: str, repo: str | None) -> None:
    from av_integrations.migration import engine
    from av_integrations.migration.state import MigrationError
    from av_plugin_sdk.errors import PluginError

    root = Path(repo) if repo else ensure_repo()
    try:
        result = engine.references(root, migration_id)
    except (MigrationError, PluginError, OSError) as error:
        fail(None, "validation", str(error), command="migrate verify")
    if result["missing"]:
        first = result["missing"][0]
        fail(None, "integrity_failed", f"{len(result['missing'])} of {result['total']} referenced files cannot be had; "
             f"the first is {first['path']} ({first['why']})", command="migrate verify", data=result)
    if _json():
        emit_json(None, "migrate verify", data=result)
        return
    click.echo(f"all {result['total']} referenced files are still at the old place" if result["total"]
               else "nothing is only referenced")


def _verify_migration(migration_id: str, repo: str | None, against_source: bool) -> None:
    from av_integrations.migration import engine
    from av_integrations.migration.state import MigrationError
    from av_plugin_sdk.errors import PluginError

    root = Path(repo) if repo else ensure_repo()
    try:
        result = engine.verify(root, migration_id, against_source=against_source)
    except (MigrationError, PluginError, OSError) as error:
        fail(None, "validation", str(error), command="migrate verify")
    if result["problems"] or result.get("source_unchanged") is False:
        why = (f"{len(result['problems'])} of {result['total']} files differ" if result["problems"]
               else "the source gives another plan today")
        fail(None, "integrity_failed", why, command="migrate verify", data=result)
    if _json():
        emit_json(None, "migrate verify", data=result)
        return
    click.echo(f"{result['checked']} of {result['total']} files are as at the source ({result['how']})")


@migrate.command("verify")
@click.argument("migration_id", required=False)
@click.option("--against-source", is_flag=True, help="Also check that the source would give the same plan today.")
@click.option("--references", is_flag=True, help="Ask the old place for every file that was only referenced.")
@click.option("--manifest", type=click.Path(exists=True, dir_okay=False), help="Check a new-machine transfer instead.")
@click.option("--repo", default=None, type=click.Path(file_okay=False), help="Project folder (default: the current directory).")
@click.option("--home", default=None, type=click.Path(file_okay=False))
def migrate_verify(migration_id, against_source, references, manifest, repo, home) -> None:
    """Check a finished migration again (MIGRATION_ID), or the files of a new-machine transfer (--manifest)."""
    from . import machine

    if bool(migration_id) == bool(manifest):
        raise click.UsageError("give a MIGRATION_ID or --manifest FILE")
    if migration_id and references:
        _verify_references(migration_id, repo)
        return
    if migration_id:
        _verify_migration(migration_id, repo, against_source)
        return
    try:
        result = machine.verify_transfer(Path(manifest), Path(repo) if repo else Path.cwd(),
                                         home=Path(home) if home else None)
    except (OSError, ValueError, KeyError) as error:
        fail(None, "validation", f"cannot verify: {error}")
    if not result["ok"]:
        first = (result["missing"] + result["different"])[0]
        fail(None, "validation",
             f"{len(result['missing'])} missing, {len(result['different'])} different of {result['checked']} files (first: {first})",
             data=result)
    if _json():
        emit_json(None, "migrate verify", data=result)
        return
    click.echo(f"{result['checked']} files checked: all identical")


@click.group()
def hardware() -> None:
    """What this machine can do, and the performance profile that suits it."""


@hardware.command("show")
def hardware_show() -> None:
    """CPU, RAM, GPU, torch, Docker and SHA-256 backend, with hints for any gap."""
    from . import machine

    facts = machine.detect_hardware()
    data = {**facts, "class": machine.hardware_class(facts), "hints": machine.hardware_hints(facts)}
    if _json():
        emit_json(None, "hardware show", data=data)
        return
    click.echo(machine.render_hardware(facts))


@hardware.command("verify")
@click.option("--quick", is_flag=True, help="Smaller buffers and matrices.")
@click.option("--cpu-only", is_flag=True, help="Skip the CUDA checks.")
@click.option("--save", is_flag=True, help="Write the result to ~/.aether-vault/hardware/<host>-verify.json.")
def hardware_verify(quick, cpu_only, save) -> None:
    """The arrival proof: SHA backends agree, CUDA works, a GPU matmul matches the CPU's."""
    from . import machine

    checks = machine.verify_hardware(cpu_only=cpu_only, quick=quick)
    failed = [c for c in checks if c["status"] == "fail"]
    report = None
    if save:
        path = machine.hardware_report_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"checks": checks, "ok": not failed}, indent=1), encoding="utf-8", newline="\n")
        report = str(path)
    if failed:
        fail(None, "validation", f"{len(failed)} check(s) failed: " + "; ".join(f"{c['name']}: {c['detail']}" for c in failed),
             data={"checks": checks, "report": report})
    if _json():
        emit_json(None, "hardware verify", data={"checks": checks, "ok": True, "report": report})
        return
    for check in checks:
        color = {"ok": "green", "skip": "yellow"}.get(check["status"], "red")
        click.secho(f"  {check['status']:<5} {check['name']:<20} {check['detail']}", fg=color)
    if report:
        click.echo(f"saved to {report}")


@hardware.command("profile")
@click.option("--set", "name", default=None, type=click.Choice(["default", "lowmem", "workstation"]),
              help="Make this the profile for every av command on this machine.")
def hardware_profile(name) -> None:
    """Show the active performance profile and its values, or switch it with --set."""
    from av_engine import perfprofile

    path = str(perfprofile._config_path())
    if name:
        path = str(perfprofile.set_profile(name))
    active = perfprofile.active_profile_name()
    data = {"active": active, "values": perfprofile.PROFILES[active], "profiles": list(perfprofile.PROFILE_NAMES),
            "config": path, "set": bool(name)}
    if _json():
        emit_json(None, "hardware profile", data=data)
        return
    click.echo(f"profile: {active}  ({path})" + ("  [saved]" if name else ""))
    for key, value in perfprofile.PROFILES[active].items():
        click.echo(f"  {key:<20}{value}")
    if not perfprofile.PROFILES[active]:
        click.echo("  (no overrides: every knob keeps its built-in default)")

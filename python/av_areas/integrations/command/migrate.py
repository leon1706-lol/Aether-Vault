"""`av migrate`: bring a project from another tool, or carry one to a new developer machine."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import EditionGroup, current_output_mode, ensure_repo

from .. import area, contracts
from . import migrate_run as moving
from .certificate import certificate
from .migrate_org import org, worker_command
from .migrate_out import migrate_to


def _json() -> bool:
    return current_output_mode() == "json"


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
    def log(line: str) -> None:
        if not _json():
            click.echo(line, err=True)

    request = contracts.ExportTransfer(dest, include_secrets, not no_claude, only, allow_dirty, registry_backup, dry_run)
    result = frame.run(area.EXPORT_TRANSFER, request, log=log)
    if output.finish("migrate export", result):
        return
    verb = "would copy" if result["dry_run"] else "copied"
    click.echo(f"{verb} {result['files']} files, {output.size_text(result['bytes'])} to {result['dest']}"
               + (f" ({result['filesystem']})" if result["filesystem"] else ""))
    for name, row in sorted(result["by_folder"].items(), key=lambda item: -item[1]["bytes"]):
        click.echo(f"  {name:<30}{row['files']:>8} files {output.size_text(row['bytes']):>12}")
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
    request = contracts.ImportTransfer(source, repo or str(Path.cwd()), home, yes, dry_run)
    result = frame.run(area.IMPORT_TRANSFER, request)
    if output.finish("migrate import", result):
        return
    if result["dry_run"]:
        click.echo(f"would write {result['targets']} files ({len(result['conflicts'])} differ from the transfer's)")
        return
    click.echo(f"wrote {result['written']}, left {result['skipped']} identical files; "
               f"Claude memory is under project key {result['claude_key']}")
    click.echo("next: av migrate verify --manifest <transfer>/manifest.json, av doctor, av hardware verify")


def _verify_references(migration_id: str, repo: str | None) -> None:
    request = contracts.CheckMigration(repo or str(ensure_repo()), migration_id)
    result = frame.run(area.CHECK_REFERENCES, request, command="migrate verify")
    if output.finish("migrate verify", result):
        return
    click.echo(f"all {result['total']} referenced files are still at the old place" if result["total"]
               else "nothing is only referenced")


def _verify_migration(migration_id: str, repo: str | None, against_source: bool) -> None:
    request = contracts.CheckMigration(repo or str(ensure_repo()), migration_id, against_source)
    result = frame.run(area.CHECK_MIGRATION, request, command="migrate verify")
    if output.finish("migrate verify", result):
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
    if bool(migration_id) == bool(manifest):
        raise click.UsageError("give a MIGRATION_ID or --manifest FILE")
    if migration_id and references:
        _verify_references(migration_id, repo)
        return
    if migration_id:
        _verify_migration(migration_id, repo, against_source)
        return
    result = frame.run(area.CHECK_TRANSFER, contracts.VerifyTransfer(manifest, repo or str(Path.cwd()), home))
    if output.finish("migrate verify", result):
        return
    click.echo(f"{result['checked']} files checked: all identical")


for _command in (org, certificate, migrate_to, worker_command, moving.guided, moving.from_source, moving.sources,
                 moving.discover_local, moving.scan_computer, moving.suggest_setup, moving.inspect_source,
                 moving.plan_group, moving.run_plan, moving.resume, moving.status, moving.history, moving.pause,
                 moving.sync, moving.cutover, moving.cancel, moving.rollback, moving.report_command, moving.hydrate):
    migrate.add_command(_command)

"""av admin backup: back up and restore the whole registry. Not tied to a repository: every call names its
database, because restoring is destructive (docs/operations/dr.md)."""
import click

from av_cli import frame
from av_cli.core import current_output_mode, emit_json

from .. import area, contracts


@click.group()
def admin() -> None:
    """Operator-facing registry administration — not repo-scoped, run against
    infrastructure directly (see docs/operations/dr.md)."""


@admin.group()
def backup() -> None:
    """Create, verify, and restore full-registry backups (Postgres + CAS objects)."""


@backup.command(name="create")
@click.argument("output_dir", type=click.Path(file_okay=False))
@click.option("--database-url", default=None, help="Full postgres[+asyncpg]:// URL. Defaults to $DATABASE_URL.")
@click.option("--data-dir", default=None, type=click.Path(exists=False),
              help="Local CAS objects directory (the AV_DATA_DIR the engine uses). "
                   "Defaults to $AV_DATA_DIR. Mutually exclusive with --engine-container.")
@click.option("--db-container", default=None,
              help="Run pg_dump inside this named Postgres container instead of requiring "
                   "pg_dump on PATH (it always ships with the postgres image).")
@click.option("--engine-container", default=None,
              help="Tar the CAS objects tree via `docker exec` against this named engine "
                   "container's /data instead of a local --data-dir.")
@click.option("--encrypt/--no-encrypt", "encrypt", default=None,
              help="Encrypt db.dump and the objects archive with the passphrase in $AV_BACKUP_PASSPHRASE "
                   "(scrypt + AES-256-GCM). Default: on when that variable is set.")
@click.option("--sign-key", default=None, type=click.Path(dir_okay=False),
              help="ed25519 PEM key that signs manifest.json. Defaults to $AV_AUDIT_SIGNING_KEY_PATH; unsigned when absent.")
def backup_create(output_dir, database_url, data_dir, db_container, engine_container, encrypt, sign_key) -> None:
    """Write a full backup (db.dump + objects archive + manifest.json) to OUTPUT_DIR."""
    made = frame.run(area.CREATE_BACKUP, contracts.CreateBackup(output_dir, database_url, data_dir, db_container,
                                                                engine_container, encrypt, sign_key))
    if current_output_mode() == "json":
        emit_json(None, "admin backup create", data=made)
        return
    click.secho(f"[OK] Backup written to {output_dir}", fg="green")
    for part in ("database", "objects"):
        meta = made[part]
        click.echo(f"  {meta['file']:<16}{meta['bytes']:>12} bytes  sha256={meta['sha256'][:12]}...")
    click.echo(f"  encrypted     {'yes' if made['encryption'] else 'no'}    signed  {'yes' if made['signed'] else 'no (no signing key)'}")
    click.echo(f"  alembic head  {made['alembic_head']}")
    click.echo(f"  tenants       {len(made['tenant_ids'])}")
    if made["objects_in_buckets"]:
        click.secho(f"  NOTE: {made['objects_in_buckets']} object(s) live in workspaces' own buckets and are not part of this backup.",
                    fg="yellow")


@backup.command(name="verify")
@click.argument("backup_dir", type=click.Path(exists=True, file_okay=False))
def backup_verify(backup_dir) -> None:
    """Recompute hashes for a backup directory and report any drift from its manifest."""
    result = frame.run(area.VERIFY_BACKUP, contracts.VerifyBackup(backup_dir))
    if current_output_mode() == "json":
        emit_json(None, "admin backup verify", data=result)
        return
    if result["problems"]:
        click.secho(f"[FAIL] {len(result['problems'])} problem(s) found:", fg="red")
        for p in result["problems"]:
            click.echo(f"  - {p}")
        raise SystemExit(15)
    click.secho("[OK] Backup verified — hashes match manifest, alembic head is known.", fg="green")


@backup.command(name="restore")
@click.argument("backup_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--database-url", default=None, help="Full postgres[+asyncpg]:// URL. Defaults to $DATABASE_URL.")
@click.option("--data-dir", default=None, type=click.Path(),
              help="Local CAS objects directory to restore into. Defaults to $AV_DATA_DIR.")
@click.option("--db-container", default=None, help="Run pg_restore inside this named Postgres container.")
@click.option("--engine-container", default=None, help="Restore the objects tree via docker exec into this named engine container's /data.")
@click.option("--force", is_flag=True, help="Restore even if the target database is not empty.")
@click.option("--allow-unsigned", is_flag=True,
              help="Restore a backup whose manifest.sig is missing or invalid (default: refuse).")
@click.option("--trusted-key", default=None,
              help="Hex ed25519 public key the manifest must be signed by (default: any valid signature).")
def backup_restore(backup_dir, database_url, data_dir, db_container, engine_container, force,
                   allow_unsigned, trusted_key) -> None:
    """Restore a backup written by `backup create` into a target database/data dir.
    Refuses to run against a non-empty database without --force -- this command has no
    way to know if "non-empty" means an old test DB or the wrong production one."""
    done = frame.run(area.RESTORE_BACKUP, contracts.RestoreBackup(backup_dir, database_url, data_dir, db_container,
                                                                  engine_container, force, allow_unsigned,
                                                                  trusted_key),
                     warn=lambda message: click.secho(message, fg="yellow", err=True))
    if current_output_mode() == "json":
        emit_json(None, "admin backup restore", data=done)
        return
    click.secho(f"[OK] Restored from {done['restored_from']}", fg="green")
    click.echo(f"  original alembic head: {done['manifest'].get('alembic_head')}")
    click.echo("  schema healed to this build's head")

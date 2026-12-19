"""av admin backup — operator-facing backup/restore for the whole registry (v1.3.2): a
Postgres logical dump (`pg_dump -Fc`) plus the CAS objects tree, always taken/restored
together. Every subcommand requires an EXPLICIT database target (`--database-url` or
`--db-container`) rather than auto-detecting "the local stack" — `restore` is destructive
and a wrong auto-detected target has bitten this repo before (development/Probleme.md).
"""

import datetime
import hashlib
import json as _json
import os
import secrets
import shutil
import subprocess
import tarfile
from pathlib import Path

import click

from .core import current_output_mode, emit_json, fail, load_contract_schema  # noqa: F401


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Settings a newer pg_dump writes that an older server doesn't know. pg_restore reports them
# and carries on, exiting 1 ("errors ignored on restore"), so the data is intact.
_BENIGN_PG_RESTORE_SETTINGS = ("transaction_timeout",)


def _pg_restore_failed(returncode: int, stderr: str) -> bool:
    if returncode == 0:
        return False
    errors = [line for line in stderr.splitlines() if "ERROR:" in line]
    if not errors:
        return True
    return not all(
        any(f'unrecognized configuration parameter "{name}"' in line for name in _BENIGN_PG_RESTORE_SETTINGS)
        for line in errors
    )


def _run_pg_restore(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if _pg_restore_failed(result.returncode, result.stderr or ""):
        fail(None, "validation", f"pg_restore failed (exit {result.returncode}): {(result.stderr or '').strip()[-2000:]}",
             command="admin backup restore")
    if result.returncode != 0:
        click.secho("pg_restore skipped a setting this older server doesn't know; the data was restored.",
                    fg="yellow", err=True)


def _to_libpq_url(url: str) -> str:
    """pg_dump/pg_restore/psql don't know the `+asyncpg` SQLAlchemy dialect suffix."""
    return url.replace("postgresql+asyncpg://", "postgresql://")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _av_version() -> str:
    from . import _version

    try:
        return _version.__version__
    except Exception:
        return "dev"


def _psql_scalar(database_url: str, sql: str, db_container: str | None) -> str:
    if db_container:
        out = subprocess.run(
            ["docker", "exec", "-i", db_container, "psql", _to_libpq_url(database_url),
             "-tAc", sql],
            check=True, capture_output=True, text=True,
        )
    else:
        out = subprocess.run(
            ["psql", _to_libpq_url(database_url), "-tAc", sql],
            check=True, capture_output=True, text=True,
        )
    return out.stdout.strip()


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
    from . import backup_security as bsec

    if encrypt is None:
        encrypt = bool(os.environ.get(bsec.ENCRYPTION_ENV_VAR))
    secret = None
    if encrypt:
        try:
            secret = bsec.passphrase()
        except bsec.BackupSecurityError as exc:
            fail(None, "validation", str(exc), command="admin backup create")
    database_url = database_url or os.environ.get("DATABASE_URL")
    if not database_url:
        fail(None, "validation",
             "No database target given -- pass --database-url or set $DATABASE_URL.",
             command="admin backup create")
    if not data_dir and not engine_container:
        data_dir = os.environ.get("AV_DATA_DIR")
    if not data_dir and not engine_container:
        fail(None, "validation",
             "No CAS objects source given -- pass --data-dir, --engine-container, or set $AV_DATA_DIR.",
             command="admin backup create")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    db_dump_path = out / "db.dump"
    json_mode = current_output_mode() == "json"

    # --- Part 1: Postgres logical dump (pg_dump -Fc — the custom format pg_restore needs).
    if db_container:
        # Dump INSIDE the container (matching pg_dump version) then docker cp it out,
        # avoiding any host/container network-reachability assumption. Random suffix, not
        # a fixed name (bandit B108) -- avoids a predictable-path symlink/race surface.
        remote_dump = f"/tmp/av-backup-db-{secrets.token_hex(8)}.dump"  # nosec B108 -- random suffix, ephemeral inside a container we exec into exclusively for this command's duration, always removed below
        subprocess.run(
            ["docker", "exec", db_container, "pg_dump", _to_libpq_url(database_url),
             "-Fc", "-f", remote_dump],
            check=True,
        )
        subprocess.run(
            ["docker", "cp", f"{db_container}:{remote_dump}", str(db_dump_path)],
            check=True,
        )
        subprocess.run(["docker", "exec", db_container, "rm", "-f", remote_dump], check=True)
    else:
        if not shutil.which("pg_dump"):
            fail(None, "validation",
                 "pg_dump not found on PATH -- install postgresql-client, or pass --db-container.",
                 command="admin backup create")
        with open(db_dump_path, "wb") as f:
            subprocess.run(["pg_dump", _to_libpq_url(database_url), "-Fc"], check=True, stdout=f)

    # --- Part 2: the CAS objects tree, plain tar, gzip'd when available. The manifest
    # records the REAL codec used, never an assumed one.
    objects_archive_path = out / "objects.tar.gz"
    if engine_container:
        with open(objects_archive_path, "wb") as f:
            subprocess.run(
                ["docker", "exec", engine_container, "tar", "czf", "-", "-C", "/data", "."],
                check=True, stdout=f,
            )
        codec = "gzip"
    else:
        data_path = Path(data_dir)
        if not data_path.is_dir():
            fail(None, "validation", f"--data-dir {data_dir!r} does not exist.",
                 command="admin backup create")
        with tarfile.open(objects_archive_path, "w:gz") as tf:
            tf.add(data_path, arcname=".")
        codec = "gzip"

    # --- Metadata: alembic head, tenant list, approximate row counts.
    try:
        alembic_head = _psql_scalar(database_url, "SELECT version_num FROM alembic_version", db_container)
    except subprocess.CalledProcessError:
        alembic_head = None
    try:
        tenant_ids = [
            t for t in _psql_scalar(database_url, "SELECT string_agg(id, ',') FROM tenants", db_container).split(",")
            if t
        ]
    except subprocess.CalledProcessError:
        tenant_ids = []
    try:
        # pg_stat_user_tables.n_live_tup is an APPROXIMATE row count, used deliberately
        # instead of a real per-table COUNT(*) sweep -- this is a manifest sanity-check
        # value, not a correctness-critical number.
        raw_counts = _psql_scalar(
            database_url,
            "SELECT string_agg(relname || ':' || n_live_tup, ',') FROM pg_stat_user_tables",
            db_container,
        )
        row_counts = {}
        for pair in raw_counts.split(","):
            if ":" in pair:
                name, count = pair.rsplit(":", 1)
                row_counts[name] = int(count)
    except subprocess.CalledProcessError:
        row_counts = {}

    if secret:
        for plain in (db_dump_path, objects_archive_path):
            sealed = plain.with_name(plain.name + ".enc")
            bsec.encrypt_file(plain, sealed, secret)
            plain.unlink()
        db_dump_path = db_dump_path.with_name("db.dump.enc")
        objects_archive_path = objects_archive_path.with_name("objects.tar.gz.enc")

    try:
        outside = int(_psql_scalar(
            database_url, "SELECT count(*) FROM object_locations WHERE backend_id IS NOT NULL", db_container) or 0)
    except (subprocess.CalledProcessError, ValueError):
        outside = 0  # a database from before own storage

    encrypted = secret is not None
    manifest = {
        "schema": "backup-manifest-1.0",
        "objects_in_buckets": outside,
        "encryption": {"alg": "scrypt-aes256gcm-chunked", "env": bsec.ENCRYPTION_ENV_VAR} if encrypted else None,
        "created_at": _now_iso(),
        "av_version": _av_version(),
        "alembic_head": alembic_head,
        "tenant_ids": tenant_ids,
        "approx_row_counts": row_counts,
        "database": {
            "file": db_dump_path.name,
            "sha256": _sha256_file(db_dump_path),
            "bytes": db_dump_path.stat().st_size,
        },
        "objects": {
            "file": objects_archive_path.name,
            "sha256": _sha256_file(objects_archive_path),
            "bytes": objects_archive_path.stat().st_size,
            "codec": codec,
        },
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(_json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    sig_path = out / bsec.SIG_FILE
    sig_path.unlink(missing_ok=True)
    signature = bsec.sign_manifest(manifest, sign_key)
    if signature:
        sig_path.write_text(_json.dumps(signature, indent=2, sort_keys=True), encoding="utf-8")
    for written in (db_dump_path, objects_archive_path, manifest_path, sig_path):
        if written.exists():
            written.chmod(0o600)  # a backup holds everything: readable by its owner only

    if json_mode:
        emit_json(None, "admin backup create", data=dict(manifest, signed=bool(signature)))
        return
    click.secho(f"[OK] Backup written to {out}", fg="green")
    click.echo(f"  {db_dump_path.name:<16}{manifest['database']['bytes']:>12} bytes  sha256={manifest['database']['sha256'][:12]}...")
    click.echo(f"  {objects_archive_path.name:<16}{manifest['objects']['bytes']:>12} bytes  sha256={manifest['objects']['sha256'][:12]}...")
    click.echo(f"  encrypted     {'yes' if secret else 'no'}    signed  {'yes' if signature else 'no (no signing key)'}")
    click.echo(f"  alembic head  {alembic_head}")
    click.echo(f"  tenants       {len(tenant_ids)}")
    if outside:
        click.secho(f"  NOTE: {outside} object(s) live in workspaces' own buckets and are not part of this backup.",
                    fg="yellow")


@backup.command(name="verify")
@click.argument("backup_dir", type=click.Path(exists=True, file_okay=False))
def backup_verify(backup_dir) -> None:
    """Recompute hashes for a backup directory and report any drift from its manifest."""
    out = Path(backup_dir)
    manifest_path = out / "manifest.json"
    json_mode = current_output_mode() == "json"
    if not manifest_path.is_file():
        fail(None, "validation", f"No manifest.json in {backup_dir}", command="admin backup verify")
    manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "backup-manifest-1.0":
        fail(None, "validation",
             f"Unrecognized manifest schema {manifest.get('schema')!r}", command="admin backup verify")

    problems = []
    for part in ("database", "objects"):
        meta = manifest.get(part, {})
        part_path = out / meta.get("file", "")
        if not part_path.is_file():
            problems.append(f"{part}: file {meta.get('file')!r} is missing")
            continue
        actual_sha = _sha256_file(part_path)
        if actual_sha != meta.get("sha256"):
            problems.append(f"{part}: sha256 mismatch (manifest={meta.get('sha256')}, actual={actual_sha})")
        actual_bytes = part_path.stat().st_size
        if actual_bytes != meta.get("bytes"):
            problems.append(f"{part}: size mismatch (manifest={meta.get('bytes')}, actual={actual_bytes})")

    from . import backup_security as bsec

    sig_path = out / bsec.SIG_FILE
    record = _json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else None
    sig_problem = bsec.verify_manifest(manifest, record)
    signature = "valid" if sig_problem is None else ("unsigned" if record is None else "invalid")
    if signature == "invalid":
        problems.append(f"signature: {sig_problem}")

    # Does THIS build's own migration chain even know about the backup's alembic head?
    known_heads = set()
    try:
        from av_server.database import _alembic_config
        from alembic.script import ScriptDirectory

        known_heads = {rev.revision for rev in ScriptDirectory.from_config(_alembic_config()).walk_revisions()}
    except Exception:  # pragma: no cover - the bundled alembic config always imports in a source/test install
        pass
    if known_heads and manifest.get("alembic_head") not in known_heads:
        problems.append(
            f"alembic_head {manifest.get('alembic_head')!r} is not in this build's known "
            f"migration chain -- restoring with this build may run unexpected migrations"
        )

    result = {"backup_dir": str(out), "ok": not problems, "problems": problems, "manifest": manifest,
              "signature": signature, "encrypted": bool(manifest.get("encryption"))}
    if json_mode:
        emit_json(None, "admin backup verify", data=result)
        return
    if problems:
        click.secho(f"[FAIL] {len(problems)} problem(s) found:", fg="red")
        for p in problems:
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
    database_url = database_url or os.environ.get("DATABASE_URL")
    if not database_url:
        fail(None, "validation",
             "No database target given -- pass --database-url or set $DATABASE_URL.",
             command="admin backup restore")
    if not data_dir and not engine_container:
        data_dir = os.environ.get("AV_DATA_DIR")
    if not data_dir and not engine_container:
        fail(None, "validation",
             "No CAS objects destination given -- pass --data-dir, --engine-container, or set $AV_DATA_DIR.",
             command="admin backup restore")

    out = Path(backup_dir)
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        fail(None, "validation", f"No manifest.json in {backup_dir}", command="admin backup restore")
    manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
    json_mode = current_output_mode() == "json"

    from . import backup_security as bsec

    sig_path = out / bsec.SIG_FILE
    record = _json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else None
    problem = bsec.verify_manifest(manifest, record, trusted_key)
    if problem and not allow_unsigned:
        fail(None, "validation", f"Refusing to restore: {problem}. Pass --allow-unsigned only for a backup you trust.",
             command="admin backup restore")
    for part in ("database", "objects"):
        meta = manifest[part]
        member = out / meta["file"]
        if member.is_file() and _sha256_file(member) != meta["sha256"]:
            fail(None, "validation", f"Refusing to restore: {meta['file']} does not match the manifest checksum.",
                 command="admin backup restore")

    scratch = None
    if manifest.get("encryption"):
        import tempfile

        try:
            secret = bsec.passphrase()
            scratch = Path(tempfile.mkdtemp(prefix="av-restore-"))
            for part in ("database", "objects"):
                name = manifest[part]["file"]
                bsec.decrypt_file(out / name, scratch / name.removesuffix(".enc"), secret)
        except bsec.BackupSecurityError as exc:
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
            fail(None, "validation", str(exc), command="admin backup restore")
        manifest = dict(manifest, database=dict(manifest["database"], file=manifest["database"]["file"].removesuffix(".enc")),
                        objects=dict(manifest["objects"], file=manifest["objects"]["file"].removesuffix(".enc")))
        out_files = scratch
    else:
        out_files = out

    try:
        _restore_body(out, out_files, manifest, database_url, data_dir, db_container, engine_container, force, json_mode)
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def _restore_body(out, files_dir, manifest, database_url, data_dir, db_container, engine_container, force,
                  json_mode) -> None:
    if not force:
        try:
            table_count = int(_psql_scalar(
                database_url,
                "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'",
                db_container,
            ))
        except subprocess.CalledProcessError:
            table_count = 0
        if table_count > 0:
            fail(None, "validation",
                 f"Target database already has {table_count} table(s) in schema public -- "
                 f"pass --force to restore anyway (this OVERWRITES it).",
                 command="admin backup restore")

    db_dump_path = files_dir / manifest["database"]["file"]
    objects_archive_path = files_dir / manifest["objects"]["file"]

    # --- Part 1: pg_restore the dump.
    if db_container:
        remote_dump = f"/tmp/av-restore-db-{secrets.token_hex(8)}.dump"  # nosec B108 -- see backup_create's identical comment
        subprocess.run(["docker", "cp", str(db_dump_path), f"{db_container}:{remote_dump}"], check=True)
        _run_pg_restore(["docker", "exec", db_container, "pg_restore", "-d", _to_libpq_url(database_url),
                         "--no-owner", "--clean", "--if-exists", remote_dump])
        subprocess.run(["docker", "exec", db_container, "rm", "-f", remote_dump], check=True)
    else:
        if not shutil.which("pg_restore"):
            fail(None, "validation",
                 "pg_restore not found on PATH -- install postgresql-client, or pass --db-container.",
                 command="admin backup restore")
        _run_pg_restore(["pg_restore", "-d", _to_libpq_url(database_url), "--no-owner", "--clean", "--if-exists",
                         str(db_dump_path)])

    # --- Part 2: extract the objects tree.
    if engine_container:
        remote_archive = f"/tmp/av-restore-objects-{secrets.token_hex(8)}.tar.gz"  # nosec B108 -- see backup_create's identical comment
        subprocess.run(["docker", "cp", str(objects_archive_path), f"{engine_container}:{remote_archive}"], check=True)
        subprocess.run(["docker", "exec", engine_container, "mkdir", "-p", "/data"], check=True)
        subprocess.run(
            ["docker", "exec", engine_container, "tar", "xzf", remote_archive, "-C", "/data"],
            check=True,
        )
        subprocess.run(["docker", "exec", engine_container, "rm", "-f", remote_archive], check=True)
    else:
        data_path = Path(data_dir)
        data_path.mkdir(parents=True, exist_ok=True)
        with tarfile.open(objects_archive_path, "r:gz") as tf:
            # `filter="data"` (PEP 706 hardening) errors on any Python without it (3.10/
            # 3.11 point releases before their security backport). `hasattr(tarfile,
            # "data_filter")` detects the backport correctly instead of a hardcoded
            # version check, so hardening is only skipped on a genuinely too-old Python.
            if hasattr(tarfile, "data_filter"):
                tf.extractall(data_path, filter="data")
            else:
                # No `data_filter` means no automatic path-traversal protection (CVE-2007-4559's
                # class of bug) -- manually reject any member resolving outside data_path
                # (absolute paths, `../` traversal, escaping symlinks) before extracting.
                base = data_path.resolve()
                for member in tf.getmembers():
                    target = (base / member.name).resolve()
                    if target != base and base not in target.parents:
                        raise ValueError(
                            f"refusing to extract {member.name!r} — resolves outside {base} "
                            "(path traversal in the backup archive)"
                        )
                tf.extractall(data_path)  # nosec B202 -- every member validated above

    # --- Part 3: bring the schema to THIS build's head (heals a backup taken on an
    # older migration chain — the same adoption path a legacy volume goes through).
    import asyncio

    from av_server.database import _apply_schema, create_async_engine

    async def _heal():
        restore_engine = create_async_engine(database_url, echo=False)
        try:
            await _apply_schema(restore_engine)
        finally:
            await restore_engine.dispose()

    asyncio.run(_heal())

    result = {"restored_from": str(out), "manifest": manifest}
    if json_mode:
        emit_json(None, "admin backup restore", data=result)
        return
    click.secho(f"[OK] Restored from {out}", fg="green")
    click.echo(f"  original alembic head: {manifest.get('alembic_head')}")
    click.echo("  schema healed to this build's head")

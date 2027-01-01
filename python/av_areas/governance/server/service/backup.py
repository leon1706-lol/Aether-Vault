"""Full-registry backups: a Postgres dump plus the objects tree, always taken and restored together.

Every operation takes an explicit database target: restoring is destructive, and guessing "the local stack" has
hit the wrong one before."""
from __future__ import annotations

import datetime
import json as _json
import os
import secrets
import shutil
import subprocess
import tarfile
from pathlib import Path

from av_core import sealing as bsec
from av_core.errors import AVError
from av_core.hashing import sha256_file

from ... import contracts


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


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_pg_restore(command: list[str], warn=None) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if _pg_restore_failed(result.returncode, result.stderr or ""):
        raise AVError("validation", f"pg_restore failed (exit {result.returncode}): {(result.stderr or '').strip()[-2000:]}")
    if result.returncode != 0 and warn:
        warn("pg_restore skipped a setting this older server doesn't know; the data was restored.")


def _to_libpq_url(url: str) -> str:
    """pg_dump/pg_restore/psql don't know the `+asyncpg` SQLAlchemy dialect suffix."""
    return url.replace("postgresql+asyncpg://", "postgresql://")


def _av_version() -> str:
    from av_core import _version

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


def create(request: contracts.CreateBackup, context) -> dict:
    """Writes db.dump, the objects archive and manifest.json into `output_dir`."""
    encrypt = request.encrypt
    if encrypt is None:
        encrypt = bool(os.environ.get(bsec.ENCRYPTION_ENV_VAR))
    secret = None
    if encrypt:
        try:
            secret = bsec.passphrase()
        except bsec.BackupSecurityError as exc:
            raise AVError("validation", str(exc)) from exc
    database_url = request.database_url or os.environ.get("DATABASE_URL")
    if not database_url:
        raise AVError("validation", "No database target given -- pass --database-url or set $DATABASE_URL.")
    data_dir, engine_container, db_container = request.data_dir, request.engine_container, request.db_container
    if not data_dir and not engine_container:
        data_dir = os.environ.get("AV_DATA_DIR")
    if not data_dir and not engine_container:
        raise AVError("validation", "No CAS objects source given -- pass --data-dir, --engine-container, or set $AV_DATA_DIR.")

    out = Path(request.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    db_dump_path = out / "db.dump"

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
            raise AVError("validation", "pg_dump not found on PATH -- install postgresql-client, or pass --db-container.")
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
            raise AVError("validation", f"--data-dir {data_dir!r} does not exist.")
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
            "sha256": sha256_file(db_dump_path),
            "bytes": db_dump_path.stat().st_size,
        },
        "objects": {
            "file": objects_archive_path.name,
            "sha256": sha256_file(objects_archive_path),
            "bytes": objects_archive_path.stat().st_size,
            "codec": codec,
        },
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(_json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    sig_path = out / bsec.SIG_FILE
    sig_path.unlink(missing_ok=True)
    signature = bsec.sign_manifest(manifest, request.sign_key)
    if signature:
        sig_path.write_text(_json.dumps(signature, indent=2, sort_keys=True), encoding="utf-8")
    for written in (db_dump_path, objects_archive_path, manifest_path, sig_path):
        if written.exists():
            written.chmod(0o600)  # a backup holds everything: readable by its owner only

    return dict(manifest, signed=bool(signature))


def verify(request: contracts.VerifyBackup, context) -> dict:
    """Recomputes the hashes of a backup and reports any drift from its manifest."""
    backup_dir = request.backup_dir
    out = Path(backup_dir)
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        raise AVError("validation", f"No manifest.json in {backup_dir}")
    manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "backup-manifest-1.0":
        raise AVError("validation", f"Unrecognized manifest schema {manifest.get('schema')!r}")

    problems = []
    for part in ("database", "objects"):
        meta = manifest.get(part, {})
        part_path = out / meta.get("file", "")
        if not part_path.is_file():
            problems.append(f"{part}: file {meta.get('file')!r} is missing")
            continue
        actual_sha = sha256_file(part_path)
        if actual_sha != meta.get("sha256"):
            problems.append(f"{part}: sha256 mismatch (manifest={meta.get('sha256')}, actual={actual_sha})")
        actual_bytes = part_path.stat().st_size
        if actual_bytes != meta.get("bytes"):
            problems.append(f"{part}: size mismatch (manifest={meta.get('bytes')}, actual={actual_bytes})")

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

    return {"backup_dir": str(out), "ok": not problems, "problems": problems, "manifest": manifest,
            "signature": signature, "encrypted": bool(manifest.get("encryption"))}


def restore(request: contracts.RestoreBackup, context) -> dict:
    """Restores into a target database and data folder; a database with tables needs `force`."""
    database_url = request.database_url or os.environ.get("DATABASE_URL")
    if not database_url:
        raise AVError("validation", "No database target given -- pass --database-url or set $DATABASE_URL.")
    backup_dir, data_dir, engine_container = request.backup_dir, request.data_dir, request.engine_container
    db_container, force = request.db_container, request.force
    if not data_dir and not engine_container:
        data_dir = os.environ.get("AV_DATA_DIR")
    if not data_dir and not engine_container:
        raise AVError("validation", "No CAS objects destination given -- pass --data-dir, --engine-container, or set $AV_DATA_DIR.")

    out = Path(backup_dir)
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        raise AVError("validation", f"No manifest.json in {backup_dir}")
    manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))

    sig_path = out / bsec.SIG_FILE
    record = _json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else None
    problem = bsec.verify_manifest(manifest, record, request.trusted_key)
    if problem and not request.allow_unsigned:
        raise AVError("validation", f"Refusing to restore: {problem}. Pass --allow-unsigned only for a backup you trust.")
    for part in ("database", "objects"):
        meta = manifest[part]
        member = out / meta["file"]
        if member.is_file() and sha256_file(member) != meta["sha256"]:
            raise AVError("validation", f"Refusing to restore: {meta['file']} does not match the manifest checksum.")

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
            raise AVError("validation", str(exc)) from exc
        manifest = dict(manifest, database=dict(manifest["database"], file=manifest["database"]["file"].removesuffix(".enc")),
                        objects=dict(manifest["objects"], file=manifest["objects"]["file"].removesuffix(".enc")))
        out_files = scratch
    else:
        out_files = out

    try:
        _restore_body(out_files, manifest, database_url, data_dir, db_container, engine_container, force,
                      context.extra.get("warn"))
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    return {"restored_from": str(out), "manifest": manifest}


def _restore_body(files_dir, manifest, database_url, data_dir, db_container, engine_container, force, warn) -> None:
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
            raise AVError("validation", f"Target database already has {table_count} table(s) in schema public -- "
                 f"pass --force to restore anyway (this OVERWRITES it).")

    db_dump_path = files_dir / manifest["database"]["file"]
    objects_archive_path = files_dir / manifest["objects"]["file"]

    # --- Part 1: pg_restore the dump.
    if db_container:
        remote_dump = f"/tmp/av-restore-db-{secrets.token_hex(8)}.dump"  # nosec B108 -- see create's identical comment
        subprocess.run(["docker", "cp", str(db_dump_path), f"{db_container}:{remote_dump}"], check=True)
        _run_pg_restore(["docker", "exec", db_container, "pg_restore", "-d", _to_libpq_url(database_url),
                         "--no-owner", "--clean", "--if-exists", remote_dump], warn)
        subprocess.run(["docker", "exec", db_container, "rm", "-f", remote_dump], check=True)
    else:
        if not shutil.which("pg_restore"):
            raise AVError("validation", "pg_restore not found on PATH -- install postgresql-client, or pass --db-container.")
        _run_pg_restore(["pg_restore", "-d", _to_libpq_url(database_url), "--no-owner", "--clean", "--if-exists",
                         str(db_dump_path)], warn)

    # --- Part 2: extract the objects tree.
    if engine_container:
        remote_archive = f"/tmp/av-restore-objects-{secrets.token_hex(8)}.tar.gz"  # nosec B108 -- see create's identical comment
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
            # `filter="data"` (PEP 706 hardening) errors on any Python without it (3.11
            # point releases before their security backport). `hasattr(tarfile,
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

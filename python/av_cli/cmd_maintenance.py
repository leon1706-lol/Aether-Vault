"""Diagnostics & upkeep: doctor/gc/list-meta speed diagnostics.

Bodies moved verbatim from main.py (Point-13 split). Patch-target names owned by
main.py (`_find_source_root`, `_update_readme_test_badge`) are accessed late-bound via
`_root.<name>` so test monkeypatching on the main namespace stays effective.
"""

import os
import sys
from pathlib import Path

import click

from av_core.outputmode import current_output_mode
from av_engine import journal, transport
from av_engine.ignore import iter_working_files
from av_engine.index import Index
from av_engine.pending import flush_pending_push, load_pending_push, save_pending_push
from av_engine.pointer import parse_pointer
from av_engine.repo import load_config, resolve_remote

from . import main as _root
from .core import _IGNORED_DIRS, _get_aether_core, emit_json, ensure_repo, fail
from . import online


@click.command()
@click.option("--compress", "compress", is_flag=True, default=False,
              help="Instead of the remote run: store this repo's large objects compressed (lossless; ids unchanged).")
@click.option("--decompress", "decompress", is_flag=True, default=False,
              help="Instead of the remote run: store every object of this repo as raw bytes again.")
@click.option("--local", "local", is_flag=True, default=False,
              help="Instead of the remote run: delete local objects that nothing refers to.")
@click.option("--dry-run", is_flag=True, default=False, help="With --local: only report what would be deleted.")
@click.option("--grace", default="14d", show_default=True,
              help="With --local: keep unreferenced objects younger than this (for example 14d, 12h, 0s).")
def gc(compress: bool, decompress: bool, local: bool, dry_run: bool, grace: str) -> None:
    """Delete unused data. --local cleans this repository (try --local --dry-run first: it deletes nothing);
    without it, the remote registry's storage is collected (AV Main)."""
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"
    if compress and decompress:
        fail(None, "validation", "Pass either --compress or --decompress, not both.")
    if local and (compress or decompress):
        fail(None, "validation", "--local cannot be combined with --compress or --decompress.")
    if dry_run and not local:
        fail(None, "validation", "--dry-run belongs to --local.")
    if local:
        from av_engine import localgc

        stats = localgc.collect(repo_root, grace_seconds=_grace_seconds(grace), dry_run=dry_run)
        if json_mode:
            emit_json(None, "gc", data={"ran": True, "local": True, "mode": "gc", **stats})
            return
        verb = "Would delete" if dry_run else "Deleted"
        click.secho(f"[OK] {verb} {stats['objects_removed']} unreferenced object(s) and "
                    f"{stats['temp_files_removed']} leftover file(s), {stats['bytes_freed']:,} bytes", fg="green")
        click.echo(f"  Kept {stats['kept_referenced']} object(s) that commits, the index, stashes or queues still name.")
        if stats["kept_within_grace"]:
            click.echo(f"  Kept {stats['kept_within_grace']} newer than --grace {grace}.")
        return
    if compress or decompress:
        from av_engine import objstore

        stats = objstore.compress_all(repo_root, decompress=decompress)
        if json_mode:
            emit_json(None, "gc", data={"ran": True, "local": True, "mode": "decompress" if decompress else "compress", **stats})
            return
        click.secho(f"[OK] {stats['converted']} object(s) rewritten, {stats['skipped']} left as they were", fg="green")
        click.echo(f"  Store size: {stats['bytes_before']:,} -> {stats['bytes_after']:,} bytes")
        return
    from .core import require_main

    require_main("Remote registry garbage collection", "gc",
                 "To clean up this computer's repository: av gc --local --dry-run")
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))

    if not client.server_available():
        if json_mode:
            emit_json(None, "gc", data={"ran": False, "reason": "server_unreachable"})
            return
        click.secho("Error: Remote server is not reachable.", fg="red")
        return

    result = client.run_gc()
    if result:
        if json_mode:
            emit_json(None, "gc", data={"ran": True, **result})
            return
        click.secho("[OK] Garbage collection complete", fg="green")
        click.echo(
            f"  Alive objects : {result.get('alive_objects', '?')}\n"
            f"  Deleted objects: {result.get('deleted_objects', '?')}\n"
            f"  Reused trees  : {result.get('reused_trees', '?')}"
        )
    else:
        if json_mode:
            emit_json(None, "gc", data={"ran": False, "reason": "gc_request_failed"})
            return
        click.secho("GC request failed. Check server logs.", fg="red")


def _grace_seconds(text: str) -> float:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    number, unit = text[:-1], text[-1:]
    if unit not in units or not number.isdigit():
        fail(None, "validation", f"Invalid --grace {text!r}: use a number with s, m, h or d, for example 14d.")
    return int(number) * units[unit]


def _print_real_repo_speed_diagnostics(repo_root: Path) -> None:
    """`av doctor --speed` — read-only timing snapshot of the current repo."""
    from . import speedcheck

    probes = speedcheck.run_real_repo_probes(repo_root, load_config, iter_working_files)
    click.echo("")
    click.secho("=== Speed diagnostics (this repo) ===", bold=True, fg="cyan")
    click.echo(f"{'Probe':<42} {'Time':>10}")
    click.echo("-" * 53)
    for label, elapsed_ms in probes:
        click.echo(f"{label:<42} {elapsed_ms:>8.1f} ms")


_POSIX = os.name == "posix"


def _project_bindings(client) -> int:
    """How many role bindings are project-scoped; 0 when the server will not say (no permission)."""
    try:
        response = online.send(client, "get", "/api/role-bindings", timeout=10)
        if response.status_code != 200:
            return 0
        return sum(1 for b in response.json()["bindings"] if b.get("scope_type") == "project")
    except Exception:
        return 0


def _loose_private_keys(keys_dir: Path) -> list[Path]:
    """Private keys that group or others can access. POSIX only: Windows modes say nothing here."""
    if not _POSIX or not keys_dir.is_dir():
        return []
    return sorted(p for p in keys_dir.rglob("*.pem") if p.stat().st_mode & 0o077)


def _edition_checks(repo_root: Path, cfg: dict, ok, warn) -> None:
    from av_engine import editions, repoformat

    from av_areas.system.service.edition import low_memory_hint, package_versions

    info = editions.describe()
    versions = package_versions()
    ok(f"Edition: AV {info['edition'].title()} ({info['source']})")
    problem = repoformat.problem(cfg)
    if problem:
        warn(problem)
    else:
        ok(f"Repository format {cfg.get('format', 1)} is readable and writable")
    if versions.get("aether-vault") and not versions.get("aether-vault-lite"):
        warn("`aether-vault` is installed without `aether-vault-lite` (an upgrade from 1.13 can leave this): "
             "run `pip install --force-reinstall --no-deps aether-vault-lite`")
    elif info["main_installed"] and versions.get("aether-vault") not in (None, versions.get("aether-vault-lite")):
        warn(f"`aether-vault` {versions['aether-vault']} and `aether-vault-lite` {versions['aether-vault-lite']} "
             "differ: run `pip install --upgrade aether-vault`")
    if versions.get("aether-vault-driver"):
        ok(f"AV Driver {versions['aether-vault-driver']} is installed (it stays off until `av driver enable`)")
    hint = low_memory_hint()
    if hint:
        ok(hint)


@click.command()
@click.option("--fix", is_flag=True, default=False,
              help="Repair fixable issues: re-link pointers, clear tmp leftovers, clear/retry pending-push entries.")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="With --fix, preview what would be repaired without changing anything.")
@click.option("--speed", "speed", is_flag=True, default=False,
              help="Also print a read-only timing snapshot of this repo's hot paths (index load, config load, file scan, storage stats).")
@click.option("--resources", "resources", is_flag=True, default=False,
              help="Also report memory: this process' and the daemon's RSS, free RAM, the effective "
                   "staging worker count, and which low-memory knobs to set on this machine.")
def doctor(fix: bool, dry_run: bool, speed: bool, resources: bool) -> None:
    """Diagnose common repo and environment problems. Read-only by default; pass --fix to
    repair what's safely recoverable, or --fix --dry-run to preview."""
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    av_dir = repo_root / ".av"

    json_mode = current_output_mode() == "json"
    checks: list[dict] = []  # structured mirror of every ok/warn/fixed call, emitted as
                              # one envelope in JSON mode instead of per-check click.secho.

    if not json_mode:
        click.secho("Aether-Vault Doctor", bold=True)
        click.secho("-------------------", bold=True)

    warning_count = 0
    fixed_count = 0
    preview = fix and dry_run  # --dry-run only means anything alongside --fix

    def ok(msg: str) -> None:
        checks.append({"level": "ok", "message": msg})
        if not json_mode:
            click.secho(f"[OK]    {msg}", fg="green")

    def warn(msg: str) -> None:
        nonlocal warning_count
        warning_count += 1
        checks.append({"level": "warn", "message": msg})
        if not json_mode:
            click.secho(f"[WARN]  {msg}", fg="yellow")

    def fixed(msg: str) -> None:
        nonlocal fixed_count
        fixed_count += 1
        checks.append({"level": "would_fix" if preview else "fixed", "message": msg})
        if not json_mode:
            label = "[WOULD FIX]" if preview else "[FIXED]"
            click.secho(f"{label} {msg}", fg="cyan")

    required = [av_dir / "objects", av_dir / "refs" / "heads", av_dir / "commits", av_dir / "HEAD"]
    missing = [str(p.relative_to(repo_root)) for p in required if not p.exists()]
    if missing:
        warn(f"Missing repository structure: {', '.join(missing)}")
    else:
        ok(f"Repository found at {av_dir}")

    aether_core = _get_aether_core()
    if aether_core:
        ok("Native core (aether_core) loaded — hashing runs at full speed")
        if hasattr(aether_core, "hash_backend"):
            backend = aether_core.hash_backend()
            label = {"sha-ni": "sha-ni (hardware-accelerated)",
                      "arm-sha2": "arm-sha2 (hardware-accelerated)",
                      "scalar": "scalar (no SHA extensions detected on this CPU)"}.get(backend, backend)
            ok(f"SHA-256 backend: {label}")
    else:
        warn("Native core (aether_core) not loaded — falling back to slower Python hashing")

    from .launcher_check import foreign_launchers

    foreign = foreign_launchers()
    if foreign:
        warn(f"`{Path(foreign[0]).name}` on PATH ({foreign[0]}) belongs to a different Python than this CLI "
             f"({sys.executable}) and shadows it: remove it or fix PATH order")
    else:
        ok("`av` on PATH belongs to this Python")
    from . import __version__
    from .launcher_check import stale_native_launcher

    baked = stale_native_launcher(__version__)
    if baked:
        warn(f"the native `av` launcher was built for {baked}, this CLI is {__version__}: it cannot reach the "
             "daemon and falls back to Python on every call. Run `pip install -e .` (or reinstall) to rebuild it")

    from av_areas.governance.command.secrets import sensitive_keys

    env_file = repo_root / ".env"
    exposed = sensitive_keys(env_file.read_text(encoding="utf-8", errors="replace")) if env_file.is_file() else []
    if exposed:
        warn(f".env holds {len(exposed)} secret(s) in plaintext ({', '.join(exposed)}): "
             "run `av secrets seal --remove-plain` and start from the sealed file")

    loose_keys = _loose_private_keys(av_dir / "keys")
    if loose_keys:
        names = ", ".join(str(p.relative_to(repo_root)) for p in loose_keys)
        if fix:
            fixed(f"{'Would set' if preview else 'Set'} 0600 on private key(s): {names}")
            if not preview:
                for key_file in loose_keys:
                    os.chmod(key_file, 0o600)
        else:
            warn(f"Private key(s) readable or writable by others: {names} (`av doctor --fix` sets 0600)")

    from .core import configured_remote

    _edition_checks(repo_root, cfg, ok, warn)
    for name, url in transport.insecure_remotes(cfg).items():
        warn(f"Remote '{name}' may receive your token over plain http ({url})")
    refused = getattr(client, "insecure", None)
    if refused:
        warn(refused)
    if configured_remote(cfg) is None:
        ok("No remote configured: everything stays local (`av remote add origin URL` adds one)")
    elif not getattr(client, "locked", False) and not refused and client.server_available():
        ok(f"Remote server {cfg.get('remote_url')} reachable")
        narrowed = _project_bindings(client)
        if narrowed:
            warn(f"{narrowed} role binding(s) are limited to one project and grant nothing outside it "
                 "(before v1.11 they applied to the whole workspace): `av role bindings`")
    else:
        warn(f"Remote server {cfg.get('remote_url')} unreachable — commits will queue locally")

    idx = Index(repo_root)
    ok(f"Index (.av/index) is valid JSON, {len(idx.entries)} entries")

    # --- Orphaned pointer entries: index entry has a pointer but its CAS object is missing ---
    # An entry with a pointer but no matching CAS object means `av checkout` would silently
    # fail to materialize that file. Split artifacts (safetensors layers, CDC chunks) check
    # their parts instead of a whole-file object.
    def _missing_parts(entry: dict, key: str) -> list[dict]:
        return [
            part for part in entry.get(key) or []
            if not (av_dir / "objects" / part["hash"][:2] / part["hash"][2:]).exists()
        ]

    def _artifact_content_missing(entry: dict) -> bool:
        if entry.get("layers"):
            return bool(_missing_parts(entry, "layers"))
        if entry.get("chunks"):
            return bool(_missing_parts(entry, "chunks"))
        return not (av_dir / "objects" / entry["hash"][:2] / entry["hash"][2:]).exists()

    orphaned = [
        rel_path
        for rel_path, entry in idx.entries.items()
        if entry.get("pointer") and _artifact_content_missing(entry)
    ]
    recovered_orphans = []
    unrecovered_orphans = []
    for rel_path in orphaned:
        entry = idx.entries[rel_path]
        can_recover = False
        parts_key = "layers" if entry.get("layers") else ("chunks" if entry.get("chunks") else None)
        if parts_key:
            missing = _missing_parts(entry, parts_key)
            if fix and preview:
                can_recover = all(client.object_exists(p["hash"]) for p in missing)
            elif fix:
                can_recover = not getattr(client, "locked", False) and client.server_available() and all(
                    client.download_object(p["hash"], av_dir / "objects" / p["hash"][:2] / p["hash"][2:])
                    for p in missing
                )
        else:
            h = entry["hash"]
            obj_path = av_dir / "objects" / h[:2] / h[2:]
            if fix and preview:
                can_recover = client.object_exists(h)
            elif fix:
                can_recover = not getattr(client, "locked", False) and client.server_available() and client.download_object(h, obj_path)
        (recovered_orphans if can_recover else unrecovered_orphans).append(rel_path)

    if recovered_orphans:
        verb = "Would re-link" if preview else "Re-linked"
        for rel_path in recovered_orphans:
            fixed(f"{verb} {rel_path} by downloading its object from the remote")
    if unrecovered_orphans:
        note = " (--fix could not recover: not available locally or on the remote)" if fix else ""
        warn(f"{len(unrecovered_orphans)} pointer entry(ies) missing their object: {', '.join(unrecovered_orphans)}{note}")
    elif not orphaned:
        pointer_count = sum(1 for e in idx.entries.values() if e.get("pointer"))
        ok(f"No orphaned pointer entries ({pointer_count} pointer(s), all matched)")

    # --- Stale .av-pointer files: pointer file on disk with no corresponding tracked entry ---
    # Left behind by a manual delete/rename of the original file outside of `av`.
    stale_pointers = []  # list of (pointer_rel_path, original_rel_path, pointer_abs_path)
    for dirpath, dirnames, files in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
        for f in files:
            if not f.endswith(".av-pointer"):
                continue
            ptr_path = Path(dirpath) / f
            original_rel = str(ptr_path.relative_to(repo_root))[: -len(".av-pointer")].replace("\\", "/")
            if original_rel not in idx.entries:
                ptr_rel = str(ptr_path.relative_to(repo_root)).replace("\\", "/")
                stale_pointers.append((ptr_rel, original_rel, ptr_path))

    recovered_stale = []
    unrecovered_stale = []
    for ptr_rel, original_rel, ptr_path in stale_pointers:
        try:
            parsed = parse_pointer(ptr_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            parsed = None
        if not parsed:
            note = " (--fix could not parse this pointer file)" if fix else ""
            unrecovered_stale.append(f"{ptr_rel}{note}")
            continue

        h, size = parsed["hash"], parsed["size"]
        obj_path = av_dir / "objects" / h[:2] / h[2:]
        object_available = obj_path.exists()

        if not object_available and fix:
            if preview:
                object_available = client.object_exists(h)
            elif not getattr(client, "locked", False) and client.server_available() and client.download_object(h, obj_path):
                object_available = True

        if object_available and fix:
            if not preview:
                idx.add_entry(original_rel, h, size, 0, "artifact", ptr_rel)
            recovered_stale.append(ptr_rel)
        elif object_available:
            unrecovered_stale.append(ptr_rel)
        else:
            note = " (--fix could not recover: object missing locally and on the remote)" if fix else ""
            unrecovered_stale.append(f"{ptr_rel}{note}")

    if recovered_stale:
        verb = "Would re-link" if preview else "Re-linked"
        for ptr_rel in recovered_stale:
            fixed(f"{verb} {ptr_rel} back into the index")
    if unrecovered_stale:
        warn(f"{len(unrecovered_stale)} stale .av-pointer file(s) with no tracked entry: {', '.join(unrecovered_stale)}")

    # --- Pending-push queue ---
    pending = load_pending_push(repo_root)
    if not fix:
        if pending:
            warn(f"{len(pending)} commit(s) pending push (.av/pending_push) — run `av push` once the server is back")
        else:
            ok("No commits pending push")
    else:
        commits_dir = av_dir / "commits"
        recoverable_pending = []
        unrecoverable_pending = []
        for entry in pending:
            if (commits_dir / f"{entry['commit_hash']}.json").exists():
                recoverable_pending.append(entry)
            else:
                unrecoverable_pending.append(entry)

        if unrecoverable_pending:
            verb = "Would clear" if preview else "Cleared"
            fixed(f"{verb} {len(unrecoverable_pending)} unrecoverable pending-push entry(ies) (commit object missing locally)")
            if not preview:
                journal.checkpoint(repo_root)
                save_pending_push(repo_root, recoverable_pending)

        if recoverable_pending:
            if preview:
                if not getattr(client, "locked", False) and client.server_available():
                    fixed(f"Would retry pushing {len(recoverable_pending)} remaining pending commit(s) (server reachable)")
                else:
                    warn(f"{len(recoverable_pending)} commit(s) pending push (.av/pending_push) — run `av push` once the server is back")
            elif not getattr(client, "locked", False) and not refused and client.server_available():
                still_pending = flush_pending_push(repo_root, client)
                pushed = len(recoverable_pending) - len(still_pending)
                if pushed:
                    fixed(f"Retried pending push queue: pushed {pushed}, {len(still_pending)} still pending")
                if still_pending:
                    warn(f"{len(still_pending)} commit(s) pending push (.av/pending_push) — run `av push` once the server is back")
            else:
                warn(f"{len(recoverable_pending)} commit(s) pending push (.av/pending_push) — run `av push` once the server is back")
        elif not pending:
            ok("No commits pending push")

    # --- *.tmp.* leftovers from an interrupted atomic write ---
    tmp_leftovers = list(av_dir.rglob("*.tmp.*"))
    if tmp_leftovers:
        names = [str(p.relative_to(repo_root)) for p in tmp_leftovers]
        if fix:
            verb = "Would remove" if preview else "Removed"
            fixed(f"{verb} {len(tmp_leftovers)} leftover temp file(s): {', '.join(names)}")
            if not preview:
                for p in tmp_leftovers:
                    p.unlink(missing_ok=True)
        else:
            warn(f"{len(tmp_leftovers)} leftover temp file(s) from an interrupted write: {', '.join(names)}")
    else:
        ok("No *.tmp.* leftover files in .av/")

    speed_probes = None
    if speed:
        if json_mode:
            from . import speedcheck

            speed_probes = [{"label": label, "elapsed_ms": elapsed_ms} for label, elapsed_ms in
                            speedcheck.run_real_repo_probes(repo_root, load_config, iter_working_files)]
        else:
            _print_real_repo_speed_diagnostics(repo_root)

    resources_report = None
    if resources:
        from .resources_report import build_resources_report, render_resources_report

        resources_report = build_resources_report(repo_root)
        if not json_mode:
            render_resources_report(resources_report, click.echo)

    if json_mode:
        emit_json(None, "doctor", data={
            "checks": checks, "warning_count": warning_count, "fixed_count": fixed_count,
            "dry_run": preview, "speed_probes": speed_probes, "resources": resources_report,
        })
        return

    click.echo("")
    suffix = " (dry run — nothing was changed)" if preview else ""
    if fixed_count and warning_count:
        verb = "would be fixed" if preview else "fixed"
        click.secho(f"{fixed_count} issue(s) {verb}, {warning_count} warning(s) remain, 0 errors.{suffix}", fg="cyan", bold=True)
    elif fixed_count:
        verb = "would be fixed" if preview else "fixed"
        click.secho(f"{fixed_count} issue(s) {verb}, 0 warnings remain, 0 errors.{suffix}", fg="cyan", bold=True)
    elif warning_count:
        click.secho(f"{warning_count} warning(s), 0 errors.{suffix}", fg="yellow", bold=True)
    else:
        click.secho(f"Everything looks good.{suffix}", fg="green", bold=True)

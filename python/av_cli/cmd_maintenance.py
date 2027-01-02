"""`av gc`: deleting data nothing refers to, here or on the registry."""

import click

from av_core.outputmode import current_output_mode
from av_engine.repo import load_config, resolve_remote

from .core import emit_json, ensure_repo, fail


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

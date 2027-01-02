"""Keeping a repository sound and small: the check of `av fsck` and the three ways of `av gc`."""
from __future__ import annotations

from av_engine.callsite import repository
from av_engine.repo import configured_remote, load_config, resolve_remote

from .. import contracts


def check(request: contracts.CheckVault, context) -> dict:
    """Objects, commits, branches and tags on this computer; what is damaged or missing is listed, not repaired."""
    from av_engine.integrity import check as check_repository

    root = repository(context)
    return check_repository(root, quick=request.quick, has_remote=configured_remote(load_config(root)) is not None)


def collect_local(request: contracts.CollectLocal, context) -> dict:
    from av_engine import localgc

    return localgc.collect(repository(context), grace_seconds=request.grace_seconds, dry_run=request.dry_run)


def recompress(request: contracts.Recompress, context) -> dict:
    from av_engine import objstore

    return objstore.compress_all(repository(context), decompress=request.decompress)


def collect_registry(request: contracts.Nothing, context) -> dict:
    """`ran` is false, with the reason, when the registry does not answer or refuses."""
    from av_engine.client import VaultClient

    root = repository(context)
    client = VaultClient(*resolve_remote(root, load_config(root)))
    if not client.server_available():
        return {"ran": False, "reason": "server_unreachable"}
    result = client.run_gc()
    if not result:
        return {"ran": False, "reason": "gc_request_failed"}
    return {"ran": True, **result}

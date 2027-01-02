"""Downloading what paths of HEAD need into `.av/objects`, without touching the working tree."""
from __future__ import annotations

from pathlib import Path

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.exceptions import NetworkError, ValidationError
from av_engine.materialize import resolve_head_tree
from av_engine.repo import load_config, require_remote, resolve_remote
from av_engine.threads import python_pool_size, resolve_threads

from .. import contracts
from .remote_side import receive_tags


def fetch(request: contracts.Fetch, context) -> dict:
    from av_engine import sync
    from av_engine.client import shared_client

    repo_root = repository(context)
    chosen = [Path(p).resolve() for p in request.paths]
    for path in chosen:
        if not path.is_relative_to(repo_root):
            raise AVError("validation", f"Path '{path}' is outside the repository.")
    rel_paths = [str(path.relative_to(repo_root)).replace("\\", "/") for path in chosen]
    tree = resolve_head_tree(repo_root)
    try:
        selected = sync.resolve_fetch_targets(
            tree, rel_paths, fetch_all=request.fetch_all, layer_names=list(request.layers),
        )
    except ValidationError as exc:
        raise AVError("validation", str(exc)) from None
    # after the paths: a wrong path is named even where there is no registry to fetch from
    if request.remote in (None, "origin"):
        require_remote(load_config(repo_root))
    try:
        given = context.extra.get("client")
        client = given() if given else shared_client(*resolve_remote(repo_root, remote=request.remote))
        pool_size = python_pool_size(resolve_threads(repo_root))
        # The tag listing is an independent round trip: overlap it with the object downloads.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as tag_pool:
            tags_future = tag_pool.submit(receive_tags, repo_root, client, load_config(repo_root))
            result = sync.download_selected_objects(repo_root, client, selected, pool_size)
            tags_received = tags_future.result()
    except NetworkError as exc:
        raise AVError("unreachable_queued", f"{exc} Safe to retry once it's back.") from None
    except ValidationError as exc:
        raise AVError("validation", str(exc)) from None

    return {"fetched": result["fetched"], "already_local": result["already_local"], "bytes": result["bytes"],
            "tags_received": tags_received}

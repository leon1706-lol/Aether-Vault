"""A new directory with a project's whole history from a registry."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from av_core.errors import AVError
from av_engine import repo as engine_repo
from av_engine.exceptions import ValidationError
from av_engine.index import Index
from av_engine.materialize import _materialize_tree
from av_engine.repo import load_config, save_config

from .. import contracts
from .remote_side import receive_tags


def _remove_partial(target: Path, created_target: bool) -> None:
    """Leaves no half-made checkout behind, so the same command can be run again."""
    shutil.rmtree(target if created_target else target / ".av", ignore_errors=True)


def clone(request: contracts.Clone, context) -> dict:
    project, directory, remote_url = request.project, request.directory, request.remote_url
    token, remote_name, compress = request.token, request.remote_name, request.compress
    from av_engine import sync
    from av_engine.client import VaultClient

    target = Path(directory).resolve() if directory else Path.cwd() / project
    if target.exists() and any(target.iterdir()):
        raise AVError("validation", f"'{target}' already exists and is not empty.")

    if "/" in project or "\\" in project or project.startswith("."):
        raise AVError("validation", f"`av clone` takes a project name or ID from a registry, not a folder: '{project}'. "
                                    "To copy a repository on this computer, copy its folder including .av and keep the "
                                    "file times (`cp -a`, or your file manager), so unchanged files do not read as "
                                    "modified.")
    url = remote_url or os.environ.get("AV_REMOTE_URL")
    if not url:
        from av_engine import editions

        if editions.is_lite():
            raise AVError("validation", "Cloning needs a registry: pass --remote-url URL (or set AV_REMOTE_URL).")
        url = "http://localhost:8000"
    api_token = token or os.environ.get("AV_API_TOKEN")
    client = VaultClient(url, api_token)
    if not client.server_available():
        raise AVError("validation", f"Registry unreachable at {url} — is the backend running?")

    try:
        proj = sync.resolve_project(client, project)
    except ValidationError as exc:
        raise AVError("validation", exc.message) from None

    pid = proj["project_id"]
    refs = client.list_refs(project_id=pid)
    branch = sync.pick_default_branch(refs, pid)
    # No refs pushed (e.g. only queued/offline commits): fall back to the newest commit,
    # which is the first row the (newest-first) listing yields.
    tip_hash = refs[f"{pid}/{branch}"] if branch is not None else None

    created_target = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    engine_repo._init_repo_structure(target, {
        "remote_url": url,
        "login_mode": "local",
        "project_id": pid,
        "project_name": proj.get("project_name") or target.name,
        **({} if compress is None else {"compress": "on" if compress else "off"}),
    })
    cfg = load_config(target)
    if api_token:
        cfg["remote_api_token"] = api_token
    if remote_name != "origin":
        from av_engine.remotes import RemoteConfigError, add_remote

        try:
            cfg = add_remote(cfg, remote_name, url)
        except RemoteConfigError as exc:
            _remove_partial(target, created_target)
            raise AVError("validation", str(exc)) from None
    if api_token or remote_name != "origin":
        save_config(target, cfg)

    # Commits are written as each page arrives (V1.6.3) -- only the tip's tree is kept in
    # memory, never the whole history. durable=False (WS4.8): a clone that's interrupted
    # mid-write is simply redone -- the fsync `write_fetched_commit` normally does
    # (~16 ms/file here, ~8 s for 500 commits) buys nothing a fresh clone attempt wouldn't
    # already recover.
    count = 0
    tip_tree: dict | None = None
    for c in sync.iter_project_commits(client, pid):
        if count == 0 and tip_hash is None:
            tip_hash = c["hash"]
        if c["hash"] == tip_hash:
            tip_tree = c.get("tree", {})
        sync.write_fetched_commit(target, c, durable=False)
        count += 1
    if count == 0:
        # Leave no half-initialized checkout behind: the "already exists and is not empty"
        # guard above would otherwise block a retry once the project has commits.
        _remove_partial(target, created_target)
        raise AVError("validation", f"Project '{proj.get('project_name')}' has no commits yet.")
    if branch is None:
        branch = "main"
    if tip_tree is None:
        tip_tree = {}

    heads_dir = target / ".av" / "refs" / "heads"
    from av_engine import refs as _refs

    _refs.set_head(target, f"ref: refs/heads/{branch}", "clone")
    _refs.write_ref(target, f"refs/heads/{branch}", tip_hash, f"clone: {tip_hash[:7]}")
    for stale in heads_dir.iterdir():
        if stale.name != branch and not stale.read_text().strip():
            stale.unlink()

    downloaded = sync.ensure_objects_local(target, client, tip_tree)
    _materialize_tree(target, client, tip_tree, Index(target))
    tags_received = receive_tags(target, client, load_config(target))

    return {
        "project_id": pid, "project_name": proj.get("project_name"),
        "directory": str(target), "branch": branch, "tip": tip_hash,
        "commits": count, "downloaded_objects": downloaded, "tags_received": tags_received,
    }

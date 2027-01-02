"""Fetching the current branch and moving onto it, only ever forwards. Histories that went apart are refused; their
commits are stored first, so `av merge` can settle them."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.commitpath import tip_run_id
from av_engine.index import Index
from av_engine.materialize import _materialize_tree, merge_blockers
from av_engine.repo import load_config

from .. import contracts
from .remote_side import receive_tags, remote_target


def pull(request: contracts.Pull, context) -> dict:
    from av_engine import sync
    from av_engine.client import VaultClient

    repo_root = repository(context)
    cfg = load_config(repo_root)

    head_content = (repo_root / ".av" / "HEAD").read_text().strip()
    if not head_content.startswith("ref: refs/heads/"):
        raise AVError("validation", "HEAD is detached — check out a branch before pulling.")
    branch = head_content.split("refs/heads/", 1)[1]
    ref_path = repo_root / ".av" / "refs" / "heads" / branch
    local_tip = ref_path.read_text().strip() if ref_path.exists() else ""

    remote_url, remote_token = remote_target(repo_root, cfg, request.remote)
    client = VaultClient(remote_url, remote_token)
    if not client.server_available():
        raise AVError("validation", f"Registry unreachable at {remote_url}.")

    remote_ref = f"{cfg['project_id']}/{branch}"
    remote_tip = client.get_ref(remote_ref)
    if not remote_tip:
        return {"pulled": False, "reason": "no_remote_branch", "branch": branch,
                "tags_received": receive_tags(repo_root, client, cfg)}
    if remote_tip == local_tip:
        return {"pulled": False, "reason": "up_to_date", "tip": local_tip,
                "tags_received": receive_tags(repo_root, client, cfg)}

    # Walk the remote chain back until it joins history we already have, storing every new
    # commit locally as we go — so even a diverged pull leaves the full picture on disk.
    # V1.6.0 (WS4.8): resolved via the paginated `include_layers=true` project listing
    # (500/page, newest first -- the gap being walked is almost always near the top) instead
    # of one `GET /api/commits/{hash}` per new commit; `_resolve` only fetches another page
    # once the chain walks past what's already been paged in.
    fetched: list[dict] = []
    cursor: str | None = remote_tip
    join_found = False
    known: dict[str, dict] = {}
    _pull_offset = 0
    _pull_exhausted = False

    def _resolve(h: str) -> dict | None:
        nonlocal _pull_offset, _pull_exhausted
        while h not in known and not _pull_exhausted:
            page = client.list_commits(cfg["project_id"], limit=500, offset=_pull_offset,
                                        include_layers=True)
            rows = (page or {}).get("commits", [])
            if not rows:
                _pull_exhausted = True
                break
            for row in rows:
                data = sync.normalize_commit_row(row)
                known[data["hash"]] = data
            next_offset = page.get("next_offset")
            if next_offset is None:
                _pull_exhausted = True
            else:
                _pull_offset = next_offset
        return known.get(h)

    while cursor:
        if cursor == local_tip:
            join_found = True
            break
        existing = sync.load_local_commit(repo_root, cursor)
        if existing is not None:
            join_found = True
            break
        data = _resolve(cursor)
        if data is None:
            raise AVError("validation", f"Remote history is broken — commit {cursor[:7]}… is referenced but "
                                        "missing from the registry.")
        sync.write_fetched_commit(repo_root, data)
        fetched.append(data)
        parents = data["parents"]
        cursor = parents[0] if parents else None

    # Fast-forwarding is only safe when the local tip is an ANCESTOR of the remote tip.
    # Joining the walked chain somewhere below the local tip isn't enough: a repo with its
    # own unpushed commits would otherwise have them silently overwritten by the remote
    # tree. Not-an-ancestor = diverged → hand off to `av merge`.
    ff_allowed = (not local_tip) or (
        join_found and sync.is_ancestor(lambda h: sync.load_local_commit(repo_root, h),
                                        local_tip, remote_tip)
    )
    if not ff_allowed:
        # Both runs are named, so that whoever runs several trainings sees which ones went apart. A divergence is
        # resolved by the same commands as a merge conflict, hence `merge_conflict`.
        raise AVError("merge_conflict", f"Local and remote '{branch}' have diverged.", {
            "reason": "diverged", "branch": branch,
            "local_tip": local_tip, "remote_tip": remote_tip,
            "local_run_id": tip_run_id(repo_root, local_tip), "remote_run_id": tip_run_id(repo_root, remote_tip),
            "remediation": [f"av merge {remote_tip[:7]}"],
        })

    idx = Index(repo_root)
    tip_data = sync.load_local_commit(repo_root, remote_tip)
    tree = tip_data.get("tree", {}) if tip_data else {}
    keep: set[str] = set()
    if not request.force:
        before = (sync.load_local_commit(repo_root, local_tip) or {}).get("tree", {}) if local_tip else {}
        dirty, keep = merge_blockers(repo_root, idx, before, tree, tree)
        if dirty:
            raise AVError("validation", "You have uncommitted changes that would be overwritten by pull.",
                          {"dirty": dirty[:20], "remediation": ["av commit -m ...", "av pull --force"]})

    sync.ensure_objects_local(repo_root, client, tree)
    _materialize_tree(repo_root, client, tree, idx, keep=keep)
    from av_engine import refs as _refs

    _refs.write_ref(repo_root, f"refs/heads/{branch}", remote_tip, "pull: fast-forward")
    tags_received = receive_tags(repo_root, client, cfg)

    return {
        "pulled": True, "branch": branch, "from": local_tip or None, "to": remote_tip,
        "new_commits": len(fetched), "tags_received": tags_received,
    }

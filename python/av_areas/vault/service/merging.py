"""A three-way merge of another branch or commit into the current one, and the steps that settle a conflicting merge.
The merge commit goes through the one commit writer."""
from __future__ import annotations

import datetime
import json
from pathlib import Path

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.commitpath import _finalize_commit, tip_run_id
from av_engine.fsutil import atomic_write_text
from av_engine.index import Index
from av_engine.materialize import _collect_dirty_paths, _materialize_tree, merge_blockers, resolve_rev
from av_engine.repo import commit_author, load_config, resolve_remote

from .. import contracts


def _write_merge_commit(repo_root, cfg, client, idx, merged: dict, *, ours: str, theirs: str, message: str,
                        result_sink) -> str:
    """The two-parent commit of `merged`, through the single commit writer."""
    from av_engine import sync

    head_path = repo_root / ".av" / "HEAD"
    branch = head_path.read_text().strip().split("refs/heads/", 1)[1]
    sync.ensure_objects_local(repo_root, client, merged)
    # `_materialize_tree` replaces idx.entries wholesale, so the already-loaded index is reused. Local edits to
    # files the merge leaves as they were stay.
    before = (sync.load_local_commit(repo_root, ours) or {}).get("tree", {})
    keep = {p for p in _collect_dirty_paths(repo_root, idx)
            if (before.get(p) or {}).get("hash") == (merged.get(p) or {}).get("hash")}
    _materialize_tree(repo_root, client, merged, idx, keep=keep)
    commit_data = {
        "parents": [ours, theirs],
        "author": commit_author(cfg),
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "message": message,
        "tree": merged,
        "tags": [],
        "metrics": {},
        "project_id": cfg["project_id"],
        "project_name": cfg["project_name"],
    }
    return _finalize_commit(
        repo_root, cfg, client,
        commit_data=commit_data, tree=merged, ref_path=repo_root / ".av" / "refs" / "heads" / branch,
        head_path=head_path, idx=idx,
        result_sink=result_sink,
    )


def _refuse_conflicts(request, repo_root, client, conflicts: list, *, ours: str, theirs: str, branch: str) -> None:
    """Writes the conflict report (and the markers, when asked) and refuses with `merge_conflict`."""
    import datetime as _dt

    target = request.target
    ours_run, theirs_run = tip_run_id(repo_root, ours), tip_run_id(repo_root, theirs)
    remediation = [
        "av merge --resolve PATH --ours|--theirs, then av merge --continue",
        f"av merge {target} --ours     # keep this branch's versions",
        f"av merge {target} --theirs   # take the target's versions",
    ]
    # Always written locally, plus to a path the caller chose; the same fields as the error's data.
    report = {
        "conflicts": conflicts, "conflict_count": len(conflicts),
        "ours": ours, "theirs": theirs, "target": target, "branch": branch,
        "ours_run_id": ours_run, "theirs_run_id": theirs_run,
        "remediation": remediation,
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
    default_report_path = repo_root / ".av" / "last_conflict.json"
    (repo_root / ".av" / "merge_state.json").unlink(missing_ok=True)  # a new merge starts clean
    atomic_write_text(default_report_path, json.dumps(report, indent=2))
    report_paths = [str(default_report_path)]
    if request.report_path:
        Path(request.report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
        report_paths.append(str(request.report_path))
    marked = None
    if request.markers:
        from av_engine import mergeflow

        marked = mergeflow.write_markers(repo_root, client)

    changed = (f"Conflict markers were written to {len(marked['marked'])} file(s)." if marked and marked["marked"]
               else "Nothing was modified.")
    raise AVError("merge_conflict",
                  f"Merge conflicts in {len(conflicts)} file(s) — both branches changed them differently. {changed}",
                  {"conflicts": conflicts[:20], "conflict_count": len(conflicts),
                   "ours": ours, "theirs": theirs,
                   "ours_run_id": ours_run, "theirs_run_id": theirs_run,
                   "remediation": remediation,
                   "report_paths": report_paths,
                   **({"markers": marked} if marked else {})})


def merge(request: contracts.Merge, context) -> dict:
    from av_engine.client import VaultClient  # when called: a program may replace it

    from av_engine import sync
    from av_engine.merge import find_merge_base, summarize_changes, three_way_tree_merge, tree_is_flat

    target, message, force = request.target, request.message, request.force
    policy_ours, policy_theirs, no_ff = request.ours, request.theirs, request.no_ff
    repo_root = repository(context)
    cfg = load_config(repo_root)
    idx = Index(repo_root)

    if not target:
        raise AVError("validation", "Name the branch or commit to merge.")

    head_content = (repo_root / ".av" / "HEAD").read_text().strip()
    if not head_content.startswith("ref: refs/heads/"):
        raise AVError("validation", "HEAD is detached — check out a branch before merging.")
    branch = head_content.split("refs/heads/", 1)[1]
    our_ref_path = repo_root / ".av" / "refs" / "heads" / branch
    ours = our_ref_path.read_text().strip() if our_ref_path.exists() else ""
    if not ours:
        raise AVError("validation", f"Branch '{branch}' has no commits yet — commit first.")
    if policy_ours and policy_theirs:
        raise AVError("validation", "--ours and --theirs are mutually exclusive.")

    # Promotion guardrail: a policy armed for the CURRENT branch is evaluated against OUR latest metrics before any
    # merge lands on it (the signature too). `force` passes it by.
    if not force:
        from av_areas.evaluation.service import policy

        policy.enforce(repo_root, branch, policy.latest_metrics_for_ref(repo_root, "HEAD"),
                       lambda ref: policy.latest_metrics_for_ref(repo_root, ref), "HEAD")

    def _resolve_target() -> str | None:
        from av_engine.refs import RevisionError

        try:
            return resolve_rev(repo_root, target)
        except RevisionError as exc:
            if exc.reason == "ambiguous_revision":
                raise
            return None

    theirs = _resolve_target()
    client = VaultClient(*resolve_remote(repo_root, cfg))
    if theirs is None and client.server_available():
        row = client.get_commit(target)
        if row:
            data = sync.normalize_commit_row(row)
            sync.write_fetched_commit(repo_root, data)
            theirs = data["hash"]
    if not theirs:
        raise AVError("validation", f"Branch or commit '{target}' not found.")
    if theirs == ours:
        return {"merged": False, "reason": "up_to_date", "tip": ours}

    load = lambda h: sync.load_local_commit(repo_root, h)

    # Make sure both sides' full trees are readable locally before computing anything;
    # fetched remote history (via av pull) already lands here, but a hand-given hash may not.
    for h in {theirs}:
        if load(h) is None and client.server_available():
            row = client.get_commit(h)
            if row:
                sync.write_fetched_commit(repo_root, sync.normalize_commit_row(row))

    base = find_merge_base(load, ours, theirs)
    if base == theirs:
        return {"merged": False, "reason": "up_to_date", "tip": ours}

    ours_tree = (load(ours) or {}).get("tree", {})
    theirs_tree = (load(theirs) or {}).get("tree", {})
    base_tree = (load(base) or {}).get("tree", {}) if base else {}
    if not all(tree_is_flat(t) for t in (base_tree, ours_tree, theirs_tree)):
        raise AVError("validation", "Merge targets a legacy-format commit ({code/artifacts} tree); "
                                    "only unified flat-tree commits (post-PR #8) can be merged.")

    fast_forward = base == ours
    merged, conflicts = three_way_tree_merge(base_tree, ours_tree, theirs_tree)
    dirty, keep = merge_blockers(repo_root, idx, ours_tree, theirs_tree if fast_forward and not no_ff else merged,
                                 theirs_tree, set(conflicts))
    if fast_forward and not no_ff and not dirty:
        sync.ensure_objects_local(repo_root, client, theirs_tree)
        _materialize_tree(repo_root, client, theirs_tree, idx, keep=keep)
        from av_engine import refs as _refs

        _refs.write_ref(repo_root, f"refs/heads/{branch}", theirs, f"merge {target}: fast-forward")
        return {"merged": True, "fast_forward": True, "branch": branch, "from": ours, "to": theirs}

    if dirty:
        raise AVError("validation", "You have uncommitted changes that would be overwritten by merge.",
                      {"dirty": dirty[:20], "remediation": ["av commit -m ...", "av stash"]})

    if conflicts and not (policy_ours or policy_theirs):
        _refuse_conflicts(request, repo_root, client, conflicts, ours=ours, theirs=theirs, branch=branch)

    policy_side = ours_tree if policy_ours else theirs_tree
    resolved_conflicts = 0
    if conflicts:
        for p in conflicts:
            entry = policy_side.get(p)
            if entry is None:
                merged.pop(p, None)
            else:
                merged[p] = entry
        resolved_conflicts = len(conflicts)

    sync.ensure_objects_local(repo_root, client, merged)
    # V1.6.0 (WS2.7): reuse the `idx` already loaded above instead of re-reading `.av/index`
    # from disk twice more -- nothing in this function writes to it between that load and
    # here, and `_materialize_tree` replaces `idx.entries` wholesale anyway, so a fresh
    # re-read would just discard what it loads.
    _materialize_tree(repo_root, client, merged, idx, keep=keep)

    outcome: dict = {}
    merge_hash = _write_merge_commit(repo_root, cfg, client, idx, merged, ours=ours, theirs=theirs,
                                     message=message or f"Merge {target} into {branch}",
                                     result_sink=context.extra.get("result_sink", outcome.update))

    added, removed, changed = summarize_changes(ours_tree, merged)
    return {
        "merged": True, "fast_forward": False, "branch": branch,
        "hash": merge_hash, "parents": [ours, theirs],
        "added": added, "removed": removed, "changed": changed,
        "conflicts_resolved": resolved_conflicts,
        "resolution": ("ours" if policy_ours else "theirs") if resolved_conflicts else None,
        "queued": outcome.get("queued", False),
        "queued_reason": outcome.get("queued_reason"),
    }


def step(request: contracts.MergeStep, context) -> dict:
    """`--resolve`, `--continue`, `--abort` and `--markers` of a conflicting merge."""
    from av_engine.client import VaultClient  # when called: a program may replace it

    from av_engine import mergeflow

    repo_root = repository(context)
    cfg = load_config(repo_root)
    resolve_path, force = request.resolve_path, request.force
    chosen = sum(map(bool, (resolve_path, request.continue_merge, request.abort_merge, request.markers)))
    if chosen != 1 or request.target:
        raise AVError("validation", "Use exactly one of --resolve PATH, --continue, --abort or --markers, without a branch.")
    if resolve_path and request.ours == request.theirs:
        raise AVError("validation", "--resolve needs exactly one of --ours or --theirs.")
    client = VaultClient(*resolve_remote(repo_root, cfg))
    if request.markers:
        return mergeflow.write_markers(repo_root, client, force=force)
    if request.abort_merge:
        return mergeflow.abort(repo_root, client, force=force)
    if resolve_path:
        result = mergeflow.resolve(repo_root, client, resolve_path, "ours" if request.ours else "theirs", force=force)
        return {"resolved": result["path"], "side": result["side"], "remaining": result["remaining"]}
    state, merged = mergeflow.resolved_tree(repo_root, force=force)
    outcome: dict = {}
    merge_hash = _write_merge_commit(repo_root, cfg, client, Index(repo_root), merged, ours=state["ours"],
                                     theirs=state["theirs"],
                                     message=request.message or f"Merge {state['target']} into {state['branch']}",
                                     result_sink=context.extra.get("result_sink", outcome.update))
    mergeflow.clear(repo_root)
    return {"merged": True, "hash": merge_hash, "parents": [state["ours"], state["theirs"]],
            "conflicts_resolved": len(state["resolutions"]), "queued": outcome.get("queued", False),
            "queued_reason": outcome.get("queued_reason"),
            # for the sentence in text mode; not part of the JSON answer
            "target": state["target"], "branch": state["branch"]}

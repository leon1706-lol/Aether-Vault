"""Remote collaboration: clone/pull/merge.

Bodies moved verbatim from main.py (Point-13 split). Patch-target names owned by
main.py (`_find_source_root`, `_update_readme_test_badge`) are accessed late-bound via
`_root.<name>` so test monkeypatching on the main namespace stays effective.
"""

import datetime  # V1.6.0 (WS2.1): core.py no longer re-exports this via `import *`.
import json
import os
from pathlib import Path

import click

from av_engine.exceptions import NetworkError, ValidationError
from av_engine.fsutil import atomic_write_text
from av_engine.index import Index
from av_engine.materialize import resolve_head_tree, resolve_rev
from av_engine.repo import load_config, resolve_remote, save_config
from av_engine.threads import python_pool_size, resolve_threads

from .core import (
    _collect_dirty_paths,
    _finalize_commit,
    _init_repo_structure,
    _materialize_tree,
    commit_author,
    compression_option,
    emit_json,
    ensure_repo,
    fail,
    merge_blockers,
    output_is_json,
    require_remote,
)


def _remote_target(repo_root, cfg: dict, remote_name: str | None) -> tuple[str, str | None]:
    """(url, token) for `--remote NAME`; the default also honours a login, keyring or environment token."""
    if remote_name and remote_name != "origin":
        return resolve_remote(repo_root, cfg, remote=remote_name)
    require_remote(cfg)
    return resolve_remote(repo_root, cfg)


def _receive_tags(repo_root, client, cfg: dict) -> list[str]:
    from av_engine.sync import receive_tags

    return receive_tags(repo_root, client, cfg)


@click.command("clone")
@click.argument("project")
@click.argument("directory", required=False)
@click.option("--remote-url", default=None, metavar="URL",
              help="Registry to clone from (default: $AV_REMOTE_URL, else http://localhost:8000).")
@click.option("--token", default=None, help="Access token for a Protected registry.")
@click.option("--remote", "remote_name", default="origin", metavar="NAME",
              help="Name to record the source registry under (default: origin; always the repo's remote_url too).")
@click.option("--compress/--no-compress", "compress", default=None,
              help="Turn object compression on or off for the cloned repository (default: off).")
def clone(project: str, directory: str | None, remote_url: str | None, token: str | None, remote_name: str,
          compress: bool | None) -> None:
    """Clone an existing project from a registry into a new directory. Downloads the
    project's full commit history and materializes the default branch's tip; the cloned
    repo inherits the source project's identity, so pushes from either copy land in the
    same project."""
    from av_engine import sync
    from av_engine.client import VaultClient

    ctx = click.get_current_context(silent=True)
    target = Path(directory).resolve() if directory else Path.cwd() / project
    if target.exists() and any(target.iterdir()):
        fail(ctx, "validation", f"'{target}' already exists and is not empty.")

    if "/" in project or "\\" in project or project.startswith("."):
        fail(ctx, "validation", f"`av clone` takes a project name or ID from a registry, not a folder: '{project}'. "
                                "To copy a repository on this computer, copy its folder including .av and keep the file "
                                "times (`cp -a`, or your file manager), so unchanged files do not read as modified.")
    url = remote_url or os.environ.get("AV_REMOTE_URL")
    if not url:
        from av_engine import editions

        if editions.is_lite():
            fail(ctx, "validation", "Cloning needs a registry: pass --remote-url URL (or set AV_REMOTE_URL).")
        url = "http://localhost:8000"
    api_token = token or os.environ.get("AV_API_TOKEN")
    client = VaultClient(url, api_token)
    if not client.server_available():
        fail(ctx, "validation", f"Registry unreachable at {url} — is the backend running?")

    try:
        proj = sync.resolve_project(client, project)
    except ValidationError as exc:
        fail(ctx, "validation", exc.message)

    pid = proj["project_id"]
    refs = client.list_refs(project_id=pid)
    branch = sync.pick_default_branch(refs, pid)
    # No refs pushed (e.g. only queued/offline commits): fall back to the newest commit,
    # which is the first row the (newest-first) listing yields.
    tip_hash = refs[f"{pid}/{branch}"] if branch is not None else None

    created_target = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    _init_repo_structure(target, {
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
            shutil_rmtree_quiet(target, created_target)
            fail(ctx, "validation", str(exc))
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
        import shutil

        shutil.rmtree(target, ignore_errors=True) if created_target else shutil.rmtree(target / ".av", ignore_errors=True)
        fail(ctx, "validation", f"Project '{proj.get('project_name')}' has no commits yet.")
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
    tags_received = _receive_tags(target, client, load_config(target))

    if output_is_json(ctx):
        emit_json(ctx, "clone", data={
            "project_id": pid, "project_name": proj.get("project_name"),
            "directory": str(target), "branch": branch, "tip": tip_hash,
            "commits": count, "downloaded_objects": downloaded, "tags_received": tags_received,
        })
        return
    msg = f"Cloned '{proj.get('project_name')}' ({count} commit(s)) into {target}"
    click.secho(msg, fg="green")
    detail = f"  branch {branch} @ [{tip_hash[:7]}]"
    if downloaded:
        detail += f" — downloaded {downloaded} object(s)"
    click.echo(detail)


def shutil_rmtree_quiet(target, created_target: bool) -> None:
    import shutil

    shutil.rmtree(target, ignore_errors=True) if created_target else shutil.rmtree(target / ".av", ignore_errors=True)


# Lives in core.py::tip_run_id() so _finalize_commit's ref-race path can share it too;
# re-exported here so nothing else breaks.
from .core import tip_run_id as _tip_run_id  # noqa: F401


@click.command()
@compression_option
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to pull from: a name from `av remote list` (default: origin).")
def pull(force: bool, remote_name: str | None) -> None:
    """Fetch the current branch from the registry and fast-forward onto it.

    Pull is deliberately fast-forward-only: when local and remote histories have diverged
    it refuses instead of guessing a merge — the fetched commits are stored locally first,
    so `av merge <remote-tip>` resolves it explicitly.
    """
    from av_engine import sync
    from av_engine.client import VaultClient

    ctx = click.get_current_context(silent=True)
    repo_root = ensure_repo()
    cfg = load_config(repo_root)

    head_content = (repo_root / ".av" / "HEAD").read_text().strip()
    if not head_content.startswith("ref: refs/heads/"):
        fail(ctx, "validation", "HEAD is detached — check out a branch before pulling.")
    branch = head_content.split("refs/heads/", 1)[1]
    ref_path = repo_root / ".av" / "refs" / "heads" / branch
    local_tip = ref_path.read_text().strip() if ref_path.exists() else ""

    remote_url, remote_token = _remote_target(repo_root, cfg, remote_name)
    client = VaultClient(remote_url, remote_token)
    if not client.server_available():
        fail(ctx, "validation", f"Registry unreachable at {remote_url}.")

    remote_ref = f"{cfg['project_id']}/{branch}"
    remote_tip = client.get_ref(remote_ref)
    if not remote_tip:
        tags_received = _receive_tags(repo_root, client, cfg)
        if output_is_json(ctx):
            emit_json(ctx, "pull", data={"pulled": False, "reason": "no_remote_branch", "branch": branch,
                                         "tags_received": tags_received})
            return
        click.secho(f"No remote branch '{branch}' on the registry — nothing to pull.", fg="yellow")
        return
    if remote_tip == local_tip:
        tags_received = _receive_tags(repo_root, client, cfg)
        if output_is_json(ctx):
            emit_json(ctx, "pull", data={"pulled": False, "reason": "up_to_date", "tip": local_tip,
                                         "tags_received": tags_received})
            return
        click.secho("Already up to date.")
        return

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
            fail(ctx, "validation",
                 f"Remote history is broken — commit {cursor[:7]}… is referenced but "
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
        # Surface the runs the two tips belong to, so an agent orchestrating multiple
        # training efforts can tell WHICH experiments diverged without walking commits by hand.
        local_run = _tip_run_id(repo_root, local_tip)
        remote_run = _tip_run_id(repo_root, remote_tip)
        remediation = [f"av merge {remote_tip[:7]}"]
        if not output_is_json(ctx):
            click.secho(
                f"Local and remote '{branch}' have diverged.\n"
                f"The remote tip [{remote_tip[:7]}] and its history are now local — resolve with:\n"
                f"  av merge {remote_tip[:7]}",
                fg="yellow",
            )
            if local_run or remote_run:
                fmt = lambda rid: f"run:{rid[:8]}…" if rid else "(no run)"
                click.echo(f"  local  tip [{local_tip[:7]}] belongs to {fmt(local_run)}")
                click.echo(f"  remote tip [{remote_tip[:7]}] belongs to {fmt(remote_run)}")
        # Reuses "merge_conflict" (exit 14) -- a divergence is resolved by the same
        # command family as a conflicting merge; the exit-code registry stays closed
        # rather than growing a new code per divergence flavor.
        fail(ctx, "merge_conflict", f"Local and remote '{branch}' have diverged.",
             data={
                 "reason": "diverged", "branch": branch,
                 "local_tip": local_tip, "remote_tip": remote_tip,
                 "local_run_id": local_run, "remote_run_id": remote_run,
                 "remediation": remediation,
             }, quiet_text=True)

    idx = Index(repo_root)
    tip_data = sync.load_local_commit(repo_root, remote_tip)
    tree = tip_data.get("tree", {}) if tip_data else {}
    keep: set[str] = set()
    if not force:
        before = (sync.load_local_commit(repo_root, local_tip) or {}).get("tree", {}) if local_tip else {}
        dirty, keep = merge_blockers(repo_root, idx, before, tree, tree)
        if dirty:
            if not output_is_json(ctx):
                click.secho(
                    "Error: You have uncommitted changes that would be overwritten by pull:",
                    fg="red",
                )
                for d in dirty[:20]:
                    click.echo(f"  {d}")
                click.secho("Commit them (or use --force to discard), then pull again.", fg="yellow")
            fail(ctx, "validation",
                 "You have uncommitted changes that would be overwritten by pull.",
                 data={"dirty": dirty[:20], "remediation": ["av commit -m ...", "av pull --force"]},
                 quiet_text=True)

    sync.ensure_objects_local(repo_root, client, tree)
    _materialize_tree(repo_root, client, tree, idx, keep=keep)
    from av_engine import refs as _refs

    _refs.write_ref(repo_root, f"refs/heads/{branch}", remote_tip, "pull: fast-forward")
    tags_received = _receive_tags(repo_root, client, cfg)

    if output_is_json(ctx):
        emit_json(ctx, "pull", data={
            "pulled": True, "branch": branch, "from": local_tip or None, "to": remote_tip,
            "new_commits": len(fetched), "tags_received": tags_received,
        })
        return
    click.secho(
        f"Fast-forwarded {branch}: {local_tip[:7] or '(empty)'} → {remote_tip[:7]} "
        f"({len(fetched)} new commit(s))",
        fg="green",
    )


@click.command()
@compression_option
@click.argument("target", required=False)
@click.option("-m", "--message", default=None, help="Override the default merge commit message.")
@click.option("--ours", "policy_ours", is_flag=True, default=False,
              help="Resolve conflicting files by keeping THIS branch's version.")
@click.option("--theirs", "policy_theirs", is_flag=True, default=False,
              help="Resolve conflicting files by taking TARGET's version.")
@click.option("--no-ff", is_flag=True, default=False,
              help="Create a merge commit even when a fast-forward would do.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Bypass an armed branch policy (recorded in output); with --resolve, --continue or --abort, "
                   "overwrite edits that are in no commit.")
@click.option("--conflict-report", "conflict_report_path", type=click.Path(), default=None,
              help="On conflict, also write the structured conflict report to this path "
                   "(always written to .av/last_conflict.json regardless of this flag).")
@click.option("--resolve", "resolve_path", default=None, metavar="PATH",
              help="After a conflict: take one side of PATH (with --ours or --theirs).")
@click.option("--continue", "continue_merge", is_flag=True, default=False,
              help="Create the merge commit once every conflict is resolved.")
@click.option("--abort", "abort_merge", is_flag=True, default=False,
              help="Forget the conflicting merge and restore this branch's files.")
@click.option("--markers", is_flag=True, default=False,
              help="On conflict, write both versions into each conflicting text file between <<<<<<< and >>>>>>>.")
def merge(target: str | None, message: str | None, policy_ours: bool, policy_theirs: bool,
          no_ff: bool, force: bool, conflict_report_path: str | None, resolve_path: str | None,
          continue_merge: bool, abort_merge: bool, markers: bool) -> None:
    """Merge another branch or commit into the current branch. Tree-level three-way merge
    against the nearest common ancestor: per file, whichever side changed wins; if BOTH
    sides changed the same file differently, the merge aborts cleanly and lists the
    conflicts for --ours/--theirs to resolve. --markers writes both versions into the
    text files instead, to be edited, added with `av add` and finished with --continue."""
    from av_engine import sync
    from av_engine.client import VaultClient
    from av_engine.merge import find_merge_base, summarize_changes, three_way_tree_merge, tree_is_flat

    ctx = click.get_current_context(silent=True)
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    idx = Index(repo_root)

    if resolve_path or continue_merge or abort_merge or (markers and not target):
        _merge_step(ctx, repo_root, cfg, target=target, message=message, resolve_path=resolve_path,
                    continue_merge=continue_merge, abort_merge=abort_merge, ours=policy_ours, theirs=policy_theirs,
                    force=force, markers=markers)
        return
    if not target:
        fail(ctx, "validation", "Name the branch or commit to merge.")

    head_content = (repo_root / ".av" / "HEAD").read_text().strip()
    if not head_content.startswith("ref: refs/heads/"):
        fail(ctx, "validation", "HEAD is detached — check out a branch before merging.")
    branch = head_content.split("refs/heads/", 1)[1]
    our_ref_path = repo_root / ".av" / "refs" / "heads" / branch
    ours = our_ref_path.read_text().strip() if our_ref_path.exists() else ""
    if not ours:
        fail(ctx, "validation", f"Branch '{branch}' has no commits yet — commit first.")
    if policy_ours and policy_theirs:
        fail(ctx, "validation", "--ours and --theirs are mutually exclusive.")

    # Promotion guardrail (v1.2.0): a policy armed for the CURRENT branch is evaluated
    # against OUR latest metrics before any merge lands on it. --force bypasses.
    if not force:
        from av_areas.evaluation.command.policy import _latest_metrics_for_ref, enforce_policy

        enforce_policy(
            repo_root, branch,
            candidate_metrics=_latest_metrics_for_ref(repo_root, "HEAD"),
            baseline_metrics_fn=lambda ref: _latest_metrics_for_ref(repo_root, ref),
            candidate_ref="HEAD",  # v1.2.5: require_signature, same "ours" semantics as above
        )

    repo_root / ".av" / "refs" / "heads"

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
        fail(ctx, "validation", f"Branch or commit '{target}' not found.")
    if theirs == ours:
        if output_is_json(ctx):
            emit_json(ctx, "merge", data={"merged": False, "reason": "up_to_date", "tip": ours})
            return
        click.secho("Already up to date.")
        return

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
        if output_is_json(ctx):
            emit_json(ctx, "merge", data={"merged": False, "reason": "up_to_date", "tip": ours})
            return
        click.secho("Already up to date.")
        return

    ours_tree = (load(ours) or {}).get("tree", {})
    theirs_tree = (load(theirs) or {}).get("tree", {})
    base_tree = (load(base) or {}).get("tree", {}) if base else {}
    if not all(tree_is_flat(t) for t in (base_tree, ours_tree, theirs_tree)):
        fail(ctx, "validation",
             "Merge targets a legacy-format commit ({code/artifacts} tree); "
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
        if output_is_json(ctx):
            emit_json(ctx, "merge", data={
                "merged": True, "fast_forward": True, "branch": branch,
                "from": ours, "to": theirs,
            })
            return
        click.secho(f"Fast-forwarded {branch}: {ours[:7]} → {theirs[:7]}", fg="green")
        return

    if dirty:
        if not output_is_json(ctx):
            click.secho(
                "Error: You have uncommitted changes that would be overwritten by merge:",
                fg="red",
            )
            for d in dirty[:20]:
                click.echo(f"  {d}")
            click.secho("Commit them (or stash them), then merge again.", fg="yellow")
        fail(ctx, "validation",
             "You have uncommitted changes that would be overwritten by merge.",
             data={"dirty": dirty[:20], "remediation": ["av commit -m ...", "av stash"]},
             quiet_text=True)

    if conflicts and not (policy_ours or policy_theirs):
        # Run attribution on the conflict path too, matching pull's divergence message --
        # reuses _tip_run_id so an agent sees WHICH runs collided, not just which files.
        ours_run = _tip_run_id(repo_root, ours)
        theirs_run = _tip_run_id(repo_root, theirs)
        remediation = [
            "av merge --resolve PATH --ours|--theirs, then av merge --continue",
            f"av merge {target} --ours     # keep this branch's versions",
            f"av merge {target} --theirs   # take the target's versions",
        ]
        if not output_is_json(ctx):
            click.secho(
                f"Merge conflicts in {len(conflicts)} file(s) — both branches changed them "
                "differently. Resolve with:",
                fg="red",
            )
            for p in conflicts[:20]:
                click.echo(f"  {p}")
            if len(conflicts) > 20:
                click.echo(f"  … and {len(conflicts) - 20} more")
            click.secho(
                '  av merge --resolve PATH --ours|--theirs   one file at a time, then av merge --continue\n'
                '  av merge --markers           write both versions into the text files and edit them\n'
                '  av merge <target> --ours     keep this branch\'s versions\n'
                '  av merge <target> --theirs   take the target\'s versions',
                fg="yellow",
            )
            if ours_run or theirs_run:
                fmt = lambda rid: f"run:{rid[:8]}…" if rid else "(no run)"
                click.echo(f"  ours   [{ours[:7]}] belongs to {fmt(ours_run)}")
                click.echo(f"  theirs [{theirs[:7]}] belongs to {fmt(theirs_run)}")

        # Structured conflict report, always written locally plus optionally to a
        # caller-chosen path -- same fields as error.data below, so JSON and file agree.
        import datetime as _dt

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
        if conflict_report_path:
            Path(conflict_report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
            report_paths.append(str(conflict_report_path))
        marked = None
        if markers:
            from av_engine import mergeflow

            marked = mergeflow.write_markers(repo_root, client)
        if not output_is_json(ctx):
            click.secho(f"  Conflict report written: {default_report_path}", fg="cyan")
            if marked:
                _say_marked(marked)

        changed = (f"Conflict markers were written to {len(marked['marked'])} file(s)." if marked and marked["marked"]
                   else "Nothing was modified.")
        fail(ctx, "merge_conflict",
             f"Merge conflicts in {len(conflicts)} file(s) — both branches changed them differently. {changed}",
             data={
                 "conflicts": conflicts[:20], "conflict_count": len(conflicts),
                 "ours": ours, "theirs": theirs,
                 "ours_run_id": ours_run, "theirs_run_id": theirs_run,
                 "remediation": remediation,
                 "report_paths": report_paths,
                 **({"markers": marked} if marked else {}),
             }, quiet_text=True)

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

    finalize_result: dict = {}
    merge_hash = _write_merge_commit(ctx, repo_root, cfg, client, idx, merged, ours=ours, theirs=theirs,
                                     message=message or f"Merge {target} into {branch}", sink=finalize_result)

    added, removed, changed = summarize_changes(ours_tree, merged)
    if output_is_json(ctx):
        emit_json(ctx, "merge", data={
            "merged": True, "fast_forward": False, "branch": branch,
            "hash": merge_hash, "parents": [ours, theirs],
            "added": added, "removed": removed, "changed": changed,
            "conflicts_resolved": resolved_conflicts,
            "resolution": ("ours" if policy_ours else "theirs") if resolved_conflicts else None,
            "queued": finalize_result.get("queued", False),
            "queued_reason": finalize_result.get("queued_reason"),
        })
        return
    note = f", {resolved_conflicts} conflict(s) auto-resolved via --{'ours' if policy_ours else 'theirs'}" \
        if resolved_conflicts else ""
    click.secho(
        f"Merged {target} into {branch}: +{added} -{removed} ~{changed} file(s)"
        f"{note} [{merge_hash[:7]}]",
        fg="green",
    )


def _write_merge_commit(ctx, repo_root, cfg, client, idx, merged: dict, *, ours: str, theirs: str, message: str,
                        sink: dict) -> str:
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
        # In JSON mode the command emits ONE envelope covering the merge and the commit's queue outcome.
        result_sink=(sink.update if output_is_json(ctx) else None),
    )


def _say_marked(result: dict) -> None:
    for path in result["marked"]:
        click.echo(f"  marked     {path}")
    for path in result["not_marked"]:
        click.echo(f"  not marked {path} (not a text file on both sides: use --resolve PATH --ours|--theirs)")
    if result["marked"]:
        click.secho("Edit the marked files, `av add` them, then `av merge --continue`.", fg="yellow")


def _merge_step(ctx, repo_root, cfg, *, target, message, resolve_path, continue_merge, abort_merge, ours, theirs,
                force, markers):
    """`--resolve`, `--continue`, `--abort` and `--markers` of a conflicting merge."""
    from av_engine import mergeflow
    from av_engine.client import VaultClient

    if sum(map(bool, (resolve_path, continue_merge, abort_merge, markers))) != 1 or target:
        fail(ctx, "validation", "Use exactly one of --resolve PATH, --continue, --abort or --markers, without a branch.")
    if resolve_path and ours == theirs:
        fail(ctx, "validation", "--resolve needs exactly one of --ours or --theirs.")
    client = VaultClient(*resolve_remote(repo_root, cfg))
    if markers:
        result = mergeflow.write_markers(repo_root, client, force=force)
        if output_is_json(ctx):
            emit_json(ctx, "merge", data=result)
            return
        _say_marked(result)
        return
    if abort_merge:
        result = mergeflow.abort(repo_root, client, force=force)
        if output_is_json(ctx):
            emit_json(ctx, "merge", data=result)
            return
        click.secho(f"Merge aborted; {len(result['restored'])} file(s) restored.", fg="green")
        return
    if resolve_path:
        result = mergeflow.resolve(repo_root, client, resolve_path, "ours" if ours else "theirs", force=force)
        if output_is_json(ctx):
            emit_json(ctx, "merge", data={"resolved": result["path"], "side": result["side"],
                                          "remaining": result["remaining"]})
            return
        click.secho(f"Resolved {result['path']} with {result['side']}.", fg="green")
        if result["remaining"]:
            click.echo("Still conflicting: " + ", ".join(result["remaining"]))
        else:
            click.echo("Everything is resolved: `av merge --continue`.")
        return
    state, merged = mergeflow.resolved_tree(repo_root, force=force)
    sink: dict = {}
    merge_hash = _write_merge_commit(ctx, repo_root, cfg, client, Index(repo_root), merged, ours=state["ours"],
                                     theirs=state["theirs"],
                                     message=message or f"Merge {state['target']} into {state['branch']}", sink=sink)
    mergeflow.clear(repo_root)
    if output_is_json(ctx):
        emit_json(ctx, "merge", data={"merged": True, "hash": merge_hash, "parents": [state["ours"], state["theirs"]],
                                      "conflicts_resolved": len(state["resolutions"]),
                                      "queued": sink.get("queued", False), "queued_reason": sink.get("queued_reason")})
        return
    click.secho(f"Merged {state['target']} into {state['branch']} [{merge_hash[:7]}]", fg="green")


@click.command("fetch")
@compression_option
@click.argument("paths", nargs=-1)
@click.option("--layer", "layer_names", multiple=True, metavar="NAME",
              help="Restrict a layer-split entry to just these named layers (repeatable). "
                   "Requires exactly one PATH — the single-layer partial-fetch capability "
                   "no other tool in the benchmark suite has (see benchmarks/README.md).")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to fetch from: a name from `av remote list` (default: origin).")
@click.option("--all", "fetch_all", is_flag=True, default=False,
              help="Prefetch every object HEAD's tree references, ignoring PATHS.")
def fetch(paths: tuple, layer_names: tuple, remote_name: str | None, fetch_all: bool) -> None:
    """Download the objects one or more tracked paths need at HEAD into `.av/objects`,
    without touching the working tree. Warms the local object store before an offline
    session, or fetches just one named layer of a large layer-split checkpoint --
    `checkout`/`stash pop`/`merge` already do this transparently as needed, so `fetch` is
    for pre-staging bytes ahead of time, not a prerequisite for them.
    """
    from av_engine import sync
    from av_engine.client import shared_client

    ctx = click.get_current_context(silent=True)
    repo_root = ensure_repo()
    json_mode = output_is_json(ctx)

    if remote_name in (None, "origin"):
        require_remote(load_config(repo_root))
    rel_paths = [str(Path(p).resolve().relative_to(repo_root)).replace("\\", "/") for p in paths]
    tree = resolve_head_tree(repo_root)
    try:
        selected = sync.resolve_fetch_targets(
            tree, rel_paths, fetch_all=fetch_all, layer_names=list(layer_names),
        )
        client = shared_client(*resolve_remote(repo_root, remote=remote_name))
        pool_size = python_pool_size(resolve_threads(repo_root))
        # The tag listing is an independent round trip: overlap it with the object downloads.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as tag_pool:
            tags_future = tag_pool.submit(_receive_tags, repo_root, client, load_config(repo_root))
            result = sync.download_selected_objects(repo_root, client, selected, pool_size)
            tags_received = tags_future.result()
    except NetworkError as exc:
        fail(ctx, "unreachable_queued", f"{exc} Safe to retry once it's back.", command="fetch")
    except ValidationError as exc:
        fail(ctx, "validation", str(exc), command="fetch")

    fetched, already_local, total_bytes = result["fetched"], result["already_local"], result["bytes"]

    if json_mode:
        emit_json(ctx, "fetch", data={
            "fetched": fetched, "already_local": already_local, "bytes": total_bytes,
            "tags_received": tags_received,
        })
        return
    if not fetched:
        click.secho(f"Nothing to fetch — {already_local} object(s) already local.", fg="green")
        return
    click.secho(
        f"Fetched {len(fetched)} object(s), {total_bytes:,} bytes "
        f"({already_local} already local).", fg="green",
    )

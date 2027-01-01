"""History & local mutations: commit/branch/checkout/log/stash/list-meta/push.

Bodies moved verbatim from main.py (Point-13 split). Patch-target names owned by
main.py (`_find_source_root`, `_update_readme_test_badge`) are accessed late-bound via
`_root.<name>` so test monkeypatching on the main namespace stays effective.
"""

import datetime  # V1.6.0 (WS2.1): core.py no longer re-exports these via `import *` --
import json
import os
import uuid  # this module's own stash-id generation needs them explicitly.
from pathlib import Path

import click

from av_core.outputmode import current_output_mode
from av_engine import worktree
from av_engine.fsutil import atomic_write_json
from av_engine.index import Index
from av_engine.materialize import resolve_head_tree
from av_engine.objects import materialize_file, remove_file_and_pointer
from av_engine.pathsafe import validate_tree_paths
from av_engine.pending import flush_pending_push
from av_engine.repo import load_config, load_registry, resolve_remote, update_registry
from av_engine.staging import get_file_meta_safe, hash_file_safe, stage_one_file
from av_engine.status import compute_status

from .core import RepoLock, compression_option, emit_json, ensure_repo, fail


@click.command()
@click.option("-m", "--message", required=True, help="Commit message.")
@click.option("-a", "--all", "stage_all", is_flag=True, default=False,
              help="Stage every changed or deleted tracked file first (new files still need `av add`).")
@click.option("--tag", "tags", multiple=True, help="Free-form tag label (repeatable).")
@click.option(
    "--metric",
    "metrics_raw",
    multiple=True,
    help="Metric in key=value format (repeatable). E.g. --metric sharpe=2.45",
)
@click.option("--no-upload", is_flag=True, default=False,
              help="Skip the registry entirely: persist locally and queue for `av push`.")
@compression_option
@click.option("--metric-sharpe", type=float, default=None, help="Sharpe ratio (legacy shorthand).")
@click.option("--metric-drawdown", type=float, default=None, help="Max drawdown (legacy shorthand).")
def commit(
    message: str,
    tags: tuple,
    metrics_raw: tuple,
    no_upload: bool,
    metric_sharpe: float | None,
    metric_drawdown: float | None,
    stage_all: bool,
) -> None:
    """Record staged changes to the repository with optional tags and metrics."""
    # V1.6.0 (Probleme.md): this used to build a VaultClient here unconditionally -- dead
    # code, never referenced again in this function (commit_staged() below builds its own,
    # lazily, only when an upload is actually going to happen) -- so every `av commit`,
    # including `--no-upload`, paid `requests`' import cost (~1.5s on the reference
    # machine) for a client object that did nothing.
    repo_root = ensure_repo()
    repo_lock = RepoLock(repo_root).acquire()
    click.get_current_context().call_on_close(repo_lock.release)
    idx = Index(repo_root)
    load_config(repo_root)

    if stage_all:
        worktree.stage_tracked(repo_root, idx)
    staged = idx.get_staged_entries()
    if not staged and not idx.removed:
        # Exit 11 (nothing_to_commit) via fail(), matching the exit-code registry and
        # av_sdk.Repo.commit()'s SDKError("nothing_to_commit").
        fail(click.get_current_context(silent=True), "nothing_to_commit", "Nothing to commit: stage files with `av add PATH` first",
             data={"reason": "nothing_to_commit"})

    # Run linkage: an active run (av run start / AV_RUN_ID) rides the commit payload so
    # the server can file it under the run without extra round trips.
    from .core import resolve_run_id

    run_id = resolve_run_id(repo_root)
    if run_id:
        tags = tuple(tags) + (f"run:{run_id}",) if f"run:{run_id}" not in tags else tags

    # --- Build metrics dict ---
    from .core import parse_metric_args

    metrics: dict = parse_metric_args(metrics_raw)
    if metric_sharpe is not None:
        metrics["sharpe"] = metric_sharpe
    if metric_drawdown is not None:
        metrics["drawdown"] = metric_drawdown

    # --- Update local metadata registry ---
    update_registry(repo_root, list(tags), metrics)

    sink_data: dict = {}
    json_sink = None
    if current_output_mode() == "json":
        def json_sink(result):
            sink_data.update(result)  # humans get echoes; JSON gets the recorded result

    # --no-upload (or AV_COMMIT_UPLOAD=0): high-frequency loops persist locally and let
    # `av push` drain later. The offline queue IS the mechanism — no separate store.
    defer_upload = no_upload or os.environ.get("AV_COMMIT_UPLOAD", "").strip().lower() in ("0", "false", "off")

    # THE shared commit path (also used by `av watch` and the av_sdk SDK).
    from .core import commit_staged

    # outcome_sink captures the final queued state unconditionally in both output modes,
    # independent of json_sink (JSON-mode only, also suppresses the human echo).
    head_hash = commit_staged(
        repo_root, message, tags=tags, metrics=metrics,
        run_id=run_id, defer_upload=defer_upload,
        result_sink=json_sink, outcome_sink=sink_data.update,
        idx=idx, repo_lock=repo_lock,  # the index loaded above for the staged check -- no second parse
    )

    if current_output_mode() == "json":
        emit_json(None, "commit", data={
            "committed": True,
            "hash": head_hash,
            "short": (head_hash or "")[:7],
            "message": message,
            "tags": list(tags),
            "metrics": metrics,
            "run_id": run_id,
            "queued": sink_data.get("queued", False),
            "queued_reason": sink_data.get("queued_reason"),
            # Present only when queued_reason == "ref_race": the colliding run + remediation.
            "ref_race": sink_data.get("ref_race"),
        })
    # Exit 0 even when queued -- queued is a SAFE, complete local outcome by design
    # (AGENTS.md non-negotiable #3), not a partial failure.


@click.command()
@click.argument("name", required=False)
@click.argument("target", required=False)
@click.option("--remote", "on_server", is_flag=True, help="With `delete NAME`: move the branch on the registry to the trash.")
@click.option("-d", "--delete", is_flag=True, help="Delete the local branch NAME (its commits stay).")
@click.option("--force", is_flag=True, help="With --delete: also when the current branch doesn't have its commits.")
def branch(name: str | None, target: str | None, on_server: bool, delete: bool, force: bool) -> None:
    """List branches, create one, `-d NAME` to delete one, or `delete NAME --remote`."""
    repo_root = ensure_repo()
    if delete:
        if not name or target is not None or on_server:
            fail(None, "validation", "Usage: av branch -d NAME", command="branch")
        try:
            tip = worktree.delete_branch(repo_root, name, force=force)
        except worktree.WorktreeError as exc:
            fail(None, "validation", exc.message, command="branch")
        if current_output_mode() == "json":
            emit_json(None, "branch", data={"deleted": name, "was": tip})
            return
        click.secho(f"Deleted branch '{name}'" + (f" (was {tip[:7]})" if tip else ""), fg="green")
        return
    if target is not None or on_server:
        _delete_remote_branch(repo_root, name, target, on_server)
        return
    json_mode = current_output_mode() == "json"

    if not name:
        listed = worktree.list_branches(repo_root)
        if json_mode:
            emit_json(None, "branch", data={"branches": listed})
            return
        for br in listed:
            if br["current"]:
                click.secho(f"* {br['name']}", fg="green")
            else:
                click.echo(f"  {br['name']}")
        return
    try:
        commit_hash = worktree.create_branch(repo_root, name)
    except worktree.WorktreeError as exc:
        fail(None, "validation", exc.message, command="branch")
    if json_mode:
        emit_json(None, "branch", data={"created": name, "at": commit_hash})
        return
    click.secho(f"Created branch '{name}'", fg="green")


def _delete_remote_branch(repo_root, action: str | None, name: str | None, on_server: bool) -> None:
    from . import admin_http

    if action != "delete" or not name or not on_server:
        fail(None, "validation", "Usage: av branch delete NAME --remote (for a local branch: av branch -d NAME).",
             command="branch")
    project_id = load_config(repo_root)["project_id"]
    data = admin_http.call(repo_root, "branch", "DELETE", f"/api/projects/{project_id}/branches/{name}",
                           missing=f"No branch '{name}' on the registry.")
    if current_output_mode() == "json":
        emit_json(None, "branch", data={"deleted": name, "trash_id": data["id"], "purge_at": data["purge_at"]})
        return
    click.echo(f"In the trash until {data['purge_at'][:10]}: `av trash restore {data['id']}` brings it back.")


@click.command()
@compression_option
@click.argument("target", required=False)
@click.option("-b", "new_branch", metavar="NAME", help="Create branch NAME (at TARGET, if given) and switch to it.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
def checkout(target: str | None, new_branch: str | None, force: bool) -> None:
    """Checkout a branch or a specific commit hash."""
    if new_branch:
        _switch_new(new_branch, target, force, "checkout")
        return
    if not target:
        raise click.UsageError("Missing argument 'TARGET'.")
    _switch_to(target, force, "checkout")


@click.command()
@compression_option
@click.argument("name", required=False)
@click.option("-c", "--create", "new_branch", metavar="NEW",
              help="Create branch NEW and switch to it; NAME, if given, is where it starts.")
@click.option("--force", "-f", is_flag=True, default=False,
              help="Discard uncommitted local changes instead of aborting.")
def switch(name: str | None, new_branch: str | None, force: bool) -> None:
    """Switch to the branch NAME, or create one with -c."""
    if new_branch:
        _switch_new(new_branch, name, force, "switch")
        return
    if not name:
        raise click.UsageError("Missing argument 'NAME'.")
    repo_root = ensure_repo()
    if not (repo_root / ".av" / "refs" / "heads" / name).exists():
        fail(None, "validation", f"No branch '{name}'. `av switch -c {name}` creates it; "
             f"`av checkout {name}` goes to a tag or commit.", command="switch")
    _switch_to(name, force, "switch")


def _switch_new(name: str, start: str | None, force: bool, command: str) -> None:
    repo_root = ensure_repo()
    try:
        if start is None:
            commit_hash = worktree.create_branch(repo_root, name)
            worktree.attach(repo_root, name)  # same commit, so local changes simply come along
            result = {"target": name, "commit_hash": commit_hash, "branch": name, "created": True}
        else:
            result = {**worktree.branch_from(repo_root, name, start, force=force, checkout_to=_checkout),
                      "created": True}
    except worktree.WorktreeError as exc:
        _refused_switch(exc, command)
    if current_output_mode() == "json":
        emit_json(None, command, data=result)
        return
    click.secho(f"Switched to a new branch '{name}'", fg="green")


def _checkout(repo_root, target: str, force: bool) -> dict:
    from av_engine.client import VaultClient

    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    return worktree.checkout(repo_root, client, target, force=force)


def _refused_switch(exc, command: str) -> None:
    dirty = getattr(exc, "dirty", None)
    if dirty and current_output_mode() != "json":
        click.secho(f"Error: You have uncommitted changes that would be overwritten by {command}:", fg="red")
        for d in dirty[:20]:
            click.echo(f"  {d}")
        if len(dirty) > 20:
            click.echo(f"  … and {len(dirty) - 20} more")
        click.secho("Commit or `av stash` them, or re-run with --force to discard.", fg="yellow")
    fail(None, "validation", exc.message, command=command, data=exc.data, quiet_text=bool(dirty))


def _switch_to(target: str, force: bool, command: str) -> None:
    repo_root = ensure_repo()
    try:
        result = _checkout(repo_root, target, force)
    except worktree.WorktreeError as exc:
        _refused_switch(exc, command)
    if current_output_mode() == "json":
        emit_json(None, command, data=result)
        return
    click.secho(f"{'Checked out' if command == 'checkout' else 'Switched to'} '{target}'", fg="green")


@click.command()
@click.option("--source", default="HEAD", show_default=True,
              help="Where to restore from: a commit hash (or unique prefix), a tag, a branch, HEAD or HEAD~1.")
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
@click.argument("paths", nargs=-1, required=True)
def restore(source: str, force: bool, paths: tuple) -> None:
    """Restore only PATHS (files or directories) from a commit.

    Unlike checkout this leaves HEAD, the index and every other file alone, so a caller can
    recover a single artifact from a dirty tree; the path reads as modified until it is added.
    Nothing is written unless every PATH is in the commit and, with no server, all its objects
    are here and intact. A missing or corrupt object fails with a non-zero exit. A file with
    changes that are in no commit is not overwritten without --force. HEAD is the commit you
    are on, HEAD~1 the one before it.
    """
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    try:
        result = worktree.restore(repo_root, client, source, paths, force=force)
    except worktree.WorktreeError as exc:
        fail(None, "validation", exc.message, command="restore", data=exc.data)

    if current_output_mode() == "json":
        emit_json(None, "restore", data=result)
        return
    click.secho(f"Restored {result['count']} file(s) from {result['source'][:7]}", fg="green")


# ---------------------------------------------------------------------------
# av log
# ---------------------------------------------------------------------------

@click.command()
@click.option("--limit", default=30, show_default=True, help="Maximum commits to show.")
@click.option("--branch", default=None,
              help="Start from this branch's tip instead of HEAD.")
@click.option("--all", "show_all", is_flag=True,
              help="List every local commit across all branches (newest first).")
def log(limit: int, branch: str | None, show_all: bool) -> None:
    """Show local commit history, newest first."""
    from av_engine import history

    repo_root = ensure_repo()
    json_mode = current_output_mode() == "json"

    if show_all:
        commits = history.collect_all_commits(repo_root, limit)
        if not commits:
            if json_mode:
                emit_json(None, "log", data={"commits": []})
                return
            click.secho("No commits yet.", fg="yellow")
            return
        decorations = history.collect_branch_decorations(repo_root)
        head_hash = None
    else:
        start, err = history.resolve_start_hash(repo_root, branch)
        if err:
            fail(None, "validation", err, command="log")
        if start is None:
            if json_mode:
                emit_json(None, "log", data={"commits": []})
                return
            click.secho("No commits yet.", fg="yellow")
            return
        commits = history.walk_history(repo_root, start, limit)
        decorations = history.collect_branch_decorations(repo_root)
        head_hash = start

    if json_mode:
        # `tree` omitted (can be large); every other field rides through as-is. `short`
        # is synthesized to match the `commit`/`checkout` envelopes' own convention.
        emit_json(None, "log", data={"commits": [
            {**{k: v for k, v in commit.items() if k != "tree"},
             "short": commit["hash"][:7],
             "decorations": decorations.get(commit["hash"], []),
             "is_head": bool(head_hash) and commit["hash"] == head_hash}
            for commit in commits
        ]})
        return

    for commit in commits:
        h = commit["hash"]
        is_head = bool(head_hash) and h == head_hash
        click.echo(history.format_log_line(commit, decorations.get(h, []), is_head))
        meta = history.format_meta_line(commit)
        if meta:
            click.echo(meta)


def _stash_dir(repo_root: Path) -> Path:
    return repo_root / ".av" / "stash"


def _list_stash_files(repo_root: Path) -> list[Path]:
    stash_dir = _stash_dir(repo_root)
    if not stash_dir.exists():
        return []
    # Filenames are timestamp-prefixed (YYYYMMDDTHHMMSSZ-<shortid>.json), so a reverse
    # lexicographic sort is already newest-first.
    return sorted(stash_dir.glob("*.json"), reverse=True)


def _resolve_stash_file(repo_root: Path, stash_id: str | None) -> Path | None:
    files = _list_stash_files(repo_root)
    if not files:
        return None
    if stash_id is None:
        return files[0]
    for f in files:
        if f.stem == stash_id or f.name == stash_id:
            return f
    return None


def _changed_since_stash(repo_root, entries) -> list[str]:
    """Files that now hold neither what was there right after the stash nor what the stash would write."""
    changed = []
    for entry in entries:
        path = repo_root / entry["rel_path"]
        if entry.get("base") and path.is_file() and hash_file_safe(str(path)) not in (entry["base"], entry.get("hash")):
            changed.append(entry["rel_path"])
    return changed


def _refuse_during_merge(repo_root) -> None:
    if (repo_root / ".av" / "last_conflict.json").exists() or (repo_root / ".av" / "merge_state.json").exists():
        from av_engine import mergeflow

        if mergeflow.in_progress(repo_root):
            fail(None, "validation", "A merge is in progress: `av merge --continue` or `av merge --abort` first.",
                 command="stash")


def _stash_push(message: str | None, include_untracked: bool = False) -> None:
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    _refuse_during_merge(repo_root)
    idx = Index(repo_root)
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
    json_mode = current_output_mode() == "json"

    staged, modified, deleted, untracked = compute_status(repo_root, idx)
    removed = list(idx.removed)  # `av rm`: a staged deletion
    # Pointer files are av's own bookkeeping next to an artifact, never something to shelve.
    new_files = sorted(p for p in untracked if p not in removed and not p.endswith(".av-pointer")) \
        if include_untracked else []

    dirty_paths = staged + [rel for rel in modified if rel not in staged]
    if not (dirty_paths or deleted or removed or new_files):
        if json_mode:
            emit_json(None, "stash", data={"stashed": False, "reason": "nothing_to_stash", "skipped_deleted": []})
            return
        click.secho("No local changes to stash", fg="yellow")
        return

    head_tree = resolve_head_tree(repo_root)
    stash_entries = []

    from av_engine import attributes

    attr_rules = attributes.load_attributes(repo_root)
    for rel_path in dirty_paths:
        was_staged = rel_path in staged
        # Edited after `add`: the added version is kept too, so pop brings back both (as Git does).
        added = dict(idx.entries[rel_path]) if was_staged and rel_path in modified else None
        if rel_path in modified:  # unstaged, or edited after `add`: what is on disk now is what must survive
            # Modified-but-unstaged: get its current content safely into the CAS first,
            # exactly the way `av add` would — so reverting the working copy below doesn't
            # lose it.
            stage_one_file(repo_root, idx, threshold_bytes, repo_root / rel_path, rel_path,
                           attributes.flags_for(attr_rules, rel_path), quiet=True)

        entry = idx.entries[rel_path]
        stash_entries.append({
            "rel_path": rel_path,
            "hash": entry["hash"],
            "size": entry["size"],
            "type": entry["type"],
            "layers": entry.get("layers", []),
            # V1.6.0 (Probleme.md): CDC-chunked artifacts were never restorable from a
            # stash at all -- only `layers` was ever recorded/passed to materialize_file,
            # so a stashed .pt/.pth/.ckpt (chunked, not layer-split) popped as an empty or
            # missing file with no error, since the whole-object branch found no local
            # blob and the server was never asked for one under the right hash either.
            "chunks": entry.get("chunks", []),
            "blocks": entry.get("blocks"),
            "pointer": entry.get("pointer"),
            "was_staged": was_staged,
            "base": head_tree.get(rel_path, {}).get("hash"),  # what pop expects to find
            **({"added": {k: added.get(k) for k in ("hash", "size", "type", "pointer", "layers", "chunks", "blocks")}}
               if added else {}),
        })

        head_data = head_tree.get(rel_path)
        if head_data:
            materialize_file(repo_root, client, rel_path, head_data["hash"],
                             head_data.get("layers", []), head_data.get("chunks", []))
            new_entry = {
                "hash": head_data["hash"],
                "size": head_data["size"],
                "mtime_ns": 0,
                "type": head_data["type"],
                "staged": False,
                "pointer": rel_path + ".av-pointer" if head_data["type"] == "artifact" else None,
            }
            if head_data.get("layers"):
                new_entry["layers"] = head_data["layers"]
            if head_data.get("chunks"):
                new_entry["chunks"] = head_data["chunks"]
            if head_data.get("blocks"):
                new_entry["blocks"] = head_data["blocks"]
            idx.entries[rel_path] = new_entry
            # Re-stat now that HEAD's content has actually been written to disk, so the index
            # matches the real (clean) file instead of the 0 placeholder above — otherwise
            # `av status` would immediately call every reverted file "modified" again.
            fpath = repo_root / rel_path
            if fpath.exists():
                m = get_file_meta_safe(str(fpath))
                idx.entries[rel_path]["size"] = m["size"]
                idx.entries[rel_path]["mtime_ns"] = m["mtime_ns"]
        else:
            # Never committed — same as `av unstage` for a new file: it disappears until
            # popped, since there's no HEAD baseline to revert to.
            remove_file_and_pointer(repo_root, rel_path)
            del idx.entries[rel_path]

    def bring_back(rel_path: str) -> None:
        """HEAD's version into the file and the index."""
        head_data = head_tree[rel_path]
        materialize_file(repo_root, client, rel_path, head_data["hash"],
                         head_data.get("layers", []), head_data.get("chunks", []))
        meta = get_file_meta_safe(str(repo_root / rel_path))
        entry = {"hash": head_data["hash"], "size": meta["size"], "mtime_ns": meta["mtime_ns"],
                 "type": head_data["type"], "staged": False,
                 "pointer": rel_path + ".av-pointer" if head_data["type"] == "artifact" else None}
        entry.update({k: head_data[k] for k in ("layers", "chunks", "blocks") if head_data.get(k)})
        idx.entries[rel_path] = entry

    def capture(rel_path: str) -> dict:
        stage_one_file(repo_root, idx, threshold_bytes, repo_root / rel_path, rel_path,
                       attributes.flags_for(attr_rules, rel_path), quiet=True)
        entry = idx.entries[rel_path]
        return {k: entry.get(k) for k in ("hash", "size", "type", "pointer", "layers", "chunks", "blocks")}

    for rel_path in deleted:  # deleted from disk, not staged
        if rel_path not in head_tree or rel_path in dirty_paths:
            continue
        stash_entries.append({"rel_path": rel_path, "deleted": True, "was_staged": False,
                              "base": head_tree[rel_path]["hash"]})
        bring_back(rel_path)
    for rel_path in removed:
        if rel_path not in head_tree:
            continue
        record = {"rel_path": rel_path, "deleted": True, "was_staged": True, "base": head_tree[rel_path]["hash"]}
        on_disk = repo_root / rel_path
        if on_disk.is_file() and hash_file_safe(str(on_disk)) != record["base"]:  # `rm --cached`, then edited
            record["kept"] = capture(rel_path)
        elif on_disk.is_file():
            record["on_disk"] = True
        if rel_path in idx.removed:  # capturing the file already tracked it again
            idx.removed.remove(rel_path)
        stash_entries.append(record)
        bring_back(rel_path)
    for rel_path in new_files:
        stash_entries.append({"rel_path": rel_path, "untracked": True, "was_staged": False, **capture(rel_path)})
        remove_file_and_pointer(repo_root, rel_path)
        del idx.entries[rel_path]

    idx.save()

    stash_dir = _stash_dir(repo_root)
    stash_dir.mkdir(parents=True, exist_ok=True)
    # Microsecond resolution, not just seconds -- two stashes created in quick succession
    # would otherwise share the same prefix and sort arbitrarily instead of newest-first.
    stash_id = f"{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%f')}-{uuid.uuid4().hex[:6]}"

    branch = "detached"
    head_path = repo_root / ".av" / "HEAD"
    if head_path.exists():
        head_content = head_path.read_text().strip()
        if head_content.startswith("ref: refs/heads/"):
            branch = head_content.split("/")[-1]

    atomic_write_json(stash_dir / f"{stash_id}.json", {
        "id": stash_id,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "branch": branch,
        "message": message,
        "entries": stash_entries,
    })

    if json_mode:
        emit_json(None, "stash", data={"stashed": True, "id": stash_id,
                                       "file_count": len(stash_entries),
                                       "skipped_deleted": []})
        return
    label = f": {message}" if message else ""
    click.secho(f"Saved working directory state: stash@{{0}}{label}", fg="green")


def _apply_deletion(repo_root, client, idx, entry: dict) -> None:
    """Deletes the file again; `av rm` is staged again, and a `rm --cached` file comes back as it was."""
    rel_path = entry["rel_path"]
    if kept := entry.get("kept"):
        materialize_file(repo_root, client, rel_path, kept["hash"], kept.get("layers") or [], kept.get("chunks") or [])
    elif not entry.get("on_disk"):
        remove_file_and_pointer(repo_root, rel_path)
    if entry["was_staged"] and rel_path in idx.entries:
        idx.stage_removal(rel_path)


def _stash_apply_or_pop(stash_id: str | None, delete_after: bool, force: bool = False) -> None:
    from av_engine.client import VaultClient

    repo_root = ensure_repo()
    _refuse_during_merge(repo_root)
    stash_file = _resolve_stash_file(repo_root, stash_id)
    json_mode = current_output_mode() == "json"
    if stash_file is None:
        msg = f"No stash found matching '{stash_id}'" if stash_id else "No stashes to apply"
        if json_mode:
            emit_json(None, "stash pop" if delete_after else "stash apply",
                      data={"applied": False, "reason": "not_found"})
            return
        click.secho(msg, fg="yellow")
        return

    with open(stash_file, "r") as f:
        record = json.load(f)

    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    idx = Index(repo_root)
    head_tree = resolve_head_tree(repo_root)  # only needed for was_staged=False entries below

    validate_tree_paths(entry["rel_path"] for entry in record["entries"])
    stashed = {entry["rel_path"]: {"hash": entry.get("hash")} for entry in record["entries"]}
    if not force and (lost := worktree._unrecorded(repo_root, stashed)):
        fail(None, "validation",
             f"{len(lost)} file(s) have changes that are in no commit and would be lost: {', '.join(lost[:5])}. "
             "Commit them first, or re-run with --force to discard them. Nothing was written; the stash is kept.",
             command="stash pop" if delete_after else "stash apply", data={"dirty_paths": lost[:20]})
    if not force and (newer := _changed_since_stash(repo_root, record["entries"])):
        fail(None, "validation",
             f"{len(newer)} file(s) were changed since they were stashed: {', '.join(newer[:5])}. --force replaces them "
             "with the stashed version (the newer one stays in history). Nothing was written; the stash is kept.",
             command="stash pop" if delete_after else "stash apply", data={"dirty_paths": newer[:20]})
    for entry in record["entries"]:
        rel_path = entry["rel_path"]
        if entry.get("deleted"):
            _apply_deletion(repo_root, client, idx, entry)
            continue
        layers = entry.get("layers", [])
        chunks = entry.get("chunks", [])
        materialize_file(repo_root, client, rel_path, entry["hash"], layers, chunks)
        if entry.get("untracked"):
            continue

        if entry["was_staged"]:
            # Was staged before the stash: restore it staged again, with the real (dirty)
            # content's hash/stat — `status()` shows staged entries as "to be committed"
            # purely from the `staged` flag, regardless of stat matching.
            meta = get_file_meta_safe(str(repo_root / rel_path))
            new_entry = {
                "hash": entry["hash"], "size": meta["size"], "mtime_ns": meta["mtime_ns"],
                "type": entry["type"], "staged": True, "pointer": entry.get("pointer"),
            }
        else:
            # Was modified-but-unstaged: working tree is restored to the dirty content
            # above, but the index entry goes back to HEAD's baseline with a deliberately
            # non-matching mtime, so `status()` reports "modified" again instead of clean.
            head_data = head_tree.get(rel_path, {})
            new_entry = {
                "hash": head_data.get("hash", entry["hash"]),
                "size": head_data.get("size", entry["size"]),
                "mtime_ns": 0,
                "type": entry["type"], "staged": False, "pointer": entry.get("pointer"),
            }
        if layers:
            new_entry["layers"] = layers
        if chunks:
            new_entry["chunks"] = chunks
        if entry.get("blocks"):
            new_entry["blocks"] = entry["blocks"]
        if added := entry.get("added"):  # staged version in the index, the later edit stays in the file
            new_entry = {**{k: v for k, v in added.items() if v}, "pointer": added.get("pointer"),
                         "mtime_ns": 0, "staged": True}
        idx.entries[rel_path] = new_entry

    idx.save()

    if delete_after:
        stash_file.unlink()

    if json_mode:
        emit_json(None, "stash pop" if delete_after else "stash apply", data={
            "applied": True, "id": stash_file.stem, "restored_count": len(record["entries"]),
            "deleted": delete_after,
        })
        return
    verb = "Popped" if delete_after else "Applied"
    click.secho(f"{verb} stash {stash_file.stem} ({len(record['entries'])} file(s) restored)", fg="green")


@click.group(invoke_without_command=True, name="stash")
@click.option("-m", "--message", default=None, help="Optional label for this stash.")
@click.option("-u", "--include-untracked", is_flag=True, default=False, help="Also shelve untracked files.")
@click.pass_context
def stash(ctx: click.Context, message: str | None, include_untracked: bool) -> None:
    """Temporarily shelve uncommitted changes: staged, modified and deleted tracked files.

    Reverts the working tree to match HEAD, as `git stash` does, so `checkout`/`switch` can proceed
    without --force. Untracked files stay unless -u is given. `av stash pop` brings everything back.
    """
    if ctx.invoked_subcommand is None:
        _stash_push(message, include_untracked)


@stash.command("push")
@click.option("-m", "--message", default=None, help="Optional label for this stash.")
@click.option("-u", "--include-untracked", is_flag=True, default=False, help="Also shelve untracked files.")
def stash_push_cmd(message: str | None, include_untracked: bool) -> None:
    """Shelve uncommitted changes (same as bare `av stash`)."""
    _stash_push(message, include_untracked)


@stash.command("list")
def stash_list_cmd() -> None:
    """List stashes, newest first."""
    repo_root = ensure_repo()
    files = _list_stash_files(repo_root)
    json_mode = current_output_mode() == "json"
    if not files:
        if json_mode:
            emit_json(None, "stash list", data={"stashes": []})
            return
        click.secho("No stashes", fg="yellow")
        return
    if json_mode:
        stashes = []
        for f in files:
            with open(f, "r") as fh:
                record = json.load(fh)
            stashes.append({"id": f.stem, "created_at": record["created_at"],
                            "branch": record.get("branch"), "message": record.get("message"),
                            "file_count": len(record["entries"])})
        emit_json(None, "stash list", data={"stashes": stashes})
        return
    for i, f in enumerate(files):
        with open(f, "r") as fh:
            record = json.load(fh)
        label = f": {record['message']}" if record.get("message") else ""
        click.echo(f"stash@{{{i}}}  {record['created_at']}  ({len(record['entries'])} file(s)){label}  [{f.stem}]")


@stash.command("pop")
@click.argument("stash_id", required=False)
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
def stash_pop_cmd(stash_id: str | None, force: bool) -> None:
    """Apply the most recent (or a given) stash, then delete it."""
    _stash_apply_or_pop(stash_id, delete_after=True, force=force)


@stash.command("apply")
@click.argument("stash_id", required=False)
@click.option("--force", is_flag=True, default=False, help="Overwrite changes that are in no commit (they are lost).")
def stash_apply_cmd(stash_id: str | None, force: bool) -> None:
    """Apply the most recent (or a given) stash, keeping it for reuse."""
    _stash_apply_or_pop(stash_id, delete_after=False, force=force)


@stash.command("drop")
@click.argument("stash_id", required=False)
def stash_drop_cmd(stash_id: str | None) -> None:
    """Delete a stash without applying it."""
    repo_root = ensure_repo()
    stash_file = _resolve_stash_file(repo_root, stash_id)
    json_mode = current_output_mode() == "json"
    if stash_file is None:
        if json_mode:
            emit_json(None, "stash drop", data={"dropped": False, "reason": "not_found"})
            return
        msg = f"No stash found matching '{stash_id}'" if stash_id else "No stashes to drop"
        click.secho(msg, fg="yellow")
        return
    stem = stash_file.stem
    stash_file.unlink()
    if json_mode:
        emit_json(None, "stash drop", data={"dropped": True, "id": stem})
        return
    click.secho(f"Dropped stash {stem}", fg="green")


@click.command("list-meta")
def list_meta() -> None:
    """Display all registered tag labels and metric keys for this repository."""
    repo_root = ensure_repo()
    reg = load_registry(repo_root)

    if current_output_mode() == "json":
        emit_json(None, "list-meta", data={
            "tags": sorted(reg["tags"]), "metrics": sorted(reg["metrics"]),
        })
        return

    click.secho("\n─── Registered Metadata ───", bold=True)

    if reg["tags"]:
        click.secho("\n  Tags:", fg="cyan")
        for t in sorted(reg["tags"]):
            click.echo(f"    • {t}")
    else:
        click.echo("\n  Tags: (none)")

    if reg["metrics"]:
        click.secho("\n  Metric Keys:", fg="cyan")
        for m in sorted(reg["metrics"]):
            click.echo(f"    • {m}")
    else:
        click.echo("\n  Metric Keys: (none)")


def _cloud_sync_on(repo_root) -> bool:
    cfg = load_config(repo_root)
    cloud = (cfg.get("remotes") or {}).get("cloud") or {}
    return bool(cloud.get("sync")) and cloud.get("url") != cfg.get("remote_url", "").rstrip("/")


@click.command()
@compression_option
@click.argument("remote_arg", required=False, metavar="[REMOTE]")
@click.option("--remote", "remote_name", default=None, metavar="NAME",
              help="Registry to push to: a name from `av remote list` (default: origin).")
@click.option("--tags", "all_tags", is_flag=True, default=False,
              help="Also (re)queue every local tag for this push, not only the pending ones.")
def push(remote_name: str | None, all_tags: bool, remote_arg: str | None) -> None:
    """Retry pushing locally committed but not-yet-synced commits (and tags) to the registry."""
    from av_engine import sync

    repo_root = ensure_repo()
    if remote_arg:
        if remote_name and remote_name != remote_arg:
            fail(None, "validation", "Name the registry once: `av push NAME`.", command="push")
        remote_name = remote_arg
    data = sync.push_queued(repo_root, remote=remote_name, all_tags=all_tags, flush=flush_pending_push)
    remote = data["remote"]
    if remote_name is None and _cloud_sync_on(repo_root):
        data["cloud"] = sync.push_queued(repo_root, remote="cloud", flush=flush_pending_push)
    if current_output_mode() == "json":
        emit_json(None, "push", data=data)
        return
    if data["reachable"] is None:
        click.secho("Nothing pending — all commits are synced.", fg="green")
        return
    if data["reachable"] is False:
        click.secho(f"The registry is not reachable. {data['still_queued']} commit(s) stay queued on this computer; "
                    "run `av push` again when it is back.", fg="yellow")
        return
    if data["drained"]:
        click.secho(f"[OK] Pushed {data['drained']} commit(s) to {remote}", fg="green")
    if data["tags_pushed"]:
        click.secho(f"[OK] Pushed {data['tags_pushed']} tag(s) to {remote}", fg="green")
    for name in data["tag_conflicts"]:
        click.secho(f"  tag '{name}' already exists on the registry at another commit", fg="yellow")
    if data["still_queued"]:
        click.secho(f"  {data['still_queued']} commit(s) still pending", fg="yellow")
    if data["tags_queued"]:
        click.secho(f"  {data['tags_queued']} tag(s) still pending (their commit is not on the registry yet)", fg="yellow")
    if data.get("cloud", {}).get("still_queued"):
        click.secho(f"  {data['cloud']['still_queued']} commit(s) still waiting for the cloud", fg="yellow")

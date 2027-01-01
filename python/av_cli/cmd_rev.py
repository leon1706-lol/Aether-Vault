"""`av show`, `av revert`, `av reset`, `av reflog`, `av ls-files`, `av ls-tree` (V1.9.0)."""
from __future__ import annotations

import os
from pathlib import Path

import click

from av_engine.commitpath import commit_staged
from av_engine.ignore import iter_working_files
from av_engine.index import Index
from av_engine.materialize import resolve_rev
from av_engine.repo import load_config, resolve_remote
from av_engine.status import compute_status

from .core import _collect_dirty_paths, _materialize_tree, current_output_mode, emit_json, ensure_repo, fail


def _commit_of(repo_root, rev: str) -> tuple[str, dict]:
    from av_engine.handoff import load_commit

    commit_hash = resolve_rev(repo_root, rev)
    commit = load_commit(repo_root, commit_hash)
    if commit is None:
        fail(None, "validation", f"Commit '{rev}' is not stored locally.")
    return commit_hash, commit


def _client(repo_root):
    from av_engine.client import VaultClient

    cfg = load_config(repo_root)
    return VaultClient(*resolve_remote(repo_root, cfg))


def _signature_status(commit: dict) -> str:
    if not isinstance(commit.get("signature"), dict):
        return "unsigned"
    from av_core.signing import SigningUnavailable, verify_signature

    try:
        ok, _ = verify_signature(commit)
    except SigningUnavailable:
        return "unverifiable"
    return "verified" if ok else "invalid"


def show_data(repo_root, rev: str) -> dict:
    """The payload of `av show`; also what `Repo.show()` returns."""
    from av_engine import refs as _refs
    from av_engine.handoff import _commit_parent, load_commit
    from av_engine.semdiff import diff_trees, human_summary

    tag = None
    try:
        tag = _refs.read_tag(repo_root, rev)
    except _refs.TagError:
        pass
    commit_hash, commit = _commit_of(repo_root, rev)
    parent = _commit_parent(commit)
    parent_tree = (load_commit(repo_root, parent) or {}).get("tree", {}) if parent else {}
    sd = diff_trees(parent_tree, commit.get("tree", {}))
    files = {kind: sorted(e["path"] if isinstance(e, dict) else e for e in entries)
             for kind, entries in sd["files"].items()}
    return {
        "hash": commit_hash, "message": commit.get("message"), "author": commit.get("author"),
        "timestamp": commit.get("timestamp"), "parents": list(commit.get("parents") or []),
        "tags": commit.get("tags") or [], "metrics": commit.get("metrics") or {},
        "run_id": commit.get("run_id"), "env_snapshot_id": commit.get("env_snapshot_id"),
        "signature": _signature_status(commit), "files": files, "summary": human_summary(sd),
        "tag": ({"name": rev, "annotated": bool(tag.get("annotated")), "tagger": (tag.get("tag") or {}).get("tagger"),
                 "time": (tag.get("tag") or {}).get("time"), "message": (tag.get("tag") or {}).get("message")} if tag else None),
    }


@click.command("show")
@click.argument("rev", required=False, default="HEAD")
@click.option("--stat", "stat", is_flag=True, help="Only the change summary, no commit header.")
@click.option("--name-only", "name_only", is_flag=True, help="Only the names of the changed files.")
def show(rev: str, stat: bool, name_only: bool) -> None:
    """Show a commit (branch, tag, HEAD~N or hash): header, metrics, signature, and what it changed.
    An annotated tag shows its tag object first."""
    repo_root = ensure_repo()
    data = show_data(repo_root, rev)
    if current_output_mode() == "json":
        emit_json(None, "show", data=data)
        return
    if name_only:
        for kind in ("added", "changed", "removed"):
            for path in data["files"].get(kind, []):
                click.echo(path)
        return
    if not stat:
        tag = data["tag"]
        if tag and tag["annotated"]:
            click.secho(f"tag {tag['name']}", fg="yellow")
            click.echo(f"Tagger: {tag['tagger']}\nDate:   {tag['time']}\n\n    {tag['message']}\n")
        click.secho(f"commit {data['hash']}", fg="yellow")
        click.echo(f"Author: {data['author']}\nDate:   {data['timestamp']}\nSignature: {data['signature']}")
        if data["run_id"]:
            click.echo(f"Run:    {data['run_id']}")
        if data["env_snapshot_id"]:
            click.echo(f"Env:    {data['env_snapshot_id']}")
        click.echo(f"\n    {data['message']}\n")
        if data["metrics"]:
            click.echo("Metrics: " + ", ".join(f"{k}={v}" for k, v in sorted(data["metrics"].items())) + "\n")
    click.echo(data["summary"])
    for kind in ("added", "changed", "removed"):
        for path in data["files"].get(kind, []):
            click.echo(f"  {kind:<8} {path}")


def _refuse_frozen(repo_root) -> None:
    from .cmd_freeze import freeze_guard

    freeze_guard(repo_root)


@click.command("revert")
@click.argument("rev")
@click.option("-m", "--message", default=None, help="Override the default 'Revert ...' message.")
@click.option("--no-commit", "no_commit", is_flag=True, help="Apply and stage the inverse change but do not commit.")
@click.option("--mainline", type=click.IntRange(min=1), default=None,
              help="For a merge commit: which parent (1-based) to revert relative to.")
def revert(rev: str, message: str | None, no_commit: bool, mainline: int | None) -> None:
    """Undo one commit by recording a NEW commit that inverts its changes (history is kept)."""
    from av_engine import refs as _refs
    from av_engine.handoff import load_commit
    from av_engine.merge import three_way_tree_merge

    repo_root = ensure_repo()
    _refuse_frozen(repo_root)
    commit_hash, commit = _commit_of(repo_root, rev)
    head = _refs.head_state(repo_root)[1]
    if not head:
        fail(None, "validation", "Nothing to revert onto: the current branch has no commits.")
    parents = _refs.commit_parents(commit)
    if len(parents) > 1 and mainline is None:
        fail(None, "validation", f"{commit_hash[:7]} is a merge commit: pass --mainline N (1..{len(parents)}).")
    if mainline is not None and mainline > max(len(parents), 1):
        fail(None, "validation", f"--mainline {mainline} is out of range for {commit_hash[:7]}.")
    parent = parents[(mainline or 1) - 1] if parents else None
    parent_tree = (load_commit(repo_root, parent) or {}).get("tree", {}) if parent else {}
    head_tree = (load_commit(repo_root, head) or {}).get("tree", {})
    merged, conflicts = three_way_tree_merge(commit.get("tree", {}), head_tree, parent_tree)
    if conflicts:
        from .core import tip_run_id

        remediation = [f"av diff {commit_hash[:7]} HEAD", "edit the listed paths by hand, then `av add` and `av commit`"]
        if current_output_mode() != "json":
            click.secho("Conflicting paths:\n" + "\n".join(f"  {p}" for p in conflicts), fg="yellow", err=True)
        fail(None, "merge_conflict", f"Cannot revert {commit_hash[:7]}: {len(conflicts)} path(s) changed since.",
             data={"conflicts": conflicts, "conflict_count": len(conflicts), "commit": commit_hash, "head": head,
                   "commit_run_id": tip_run_id(repo_root, commit_hash), "head_run_id": tip_run_id(repo_root, head),
                   "remediation": remediation})
    if merged == head_tree:
        fail(None, "nothing_to_commit", f"Reverting {commit_hash[:7]} changes nothing.")

    idx = Index(repo_root)
    if _collect_dirty_paths(repo_root, idx, merged):
        fail(None, "validation", "Working tree has uncommitted changes: commit or stash them before reverting.")
    _materialize_tree(repo_root, _client(repo_root), merged, idx)
    idx = Index(repo_root)
    for path in set(merged) | set(head_tree):
        if merged.get(path) != head_tree.get(path):
            if path in merged:
                idx.entries[path]["staged"] = True
            else:
                idx.removed.append(path)
    idx.save()
    json_mode = current_output_mode() == "json"
    if no_commit:
        if json_mode:
            emit_json(None, "revert", data={"reverted": commit_hash, "commit": None, "queued": False})
        else:
            click.secho(f"Reverted {commit_hash[:7]} in the working tree and index; run `av commit`.", fg="green")
        return
    first_line = (commit.get("message") or commit_hash[:7]).splitlines()[0]
    outcome: dict = {}
    new_hash = commit_staged(repo_root, message or f'Revert "{first_line}"', idx=idx,
                             result_sink=(lambda r: None) if json_mode else None, outcome_sink=outcome.update)
    if json_mode:
        emit_json(None, "revert", data={"reverted": commit_hash, "commit": new_hash,
                                        "queued": outcome.get("queued", False)})
        return
    click.secho(f"Reverted {commit_hash[:7]} in {str(new_hash)[:7]}", fg="green")


@click.command("reset")
@click.argument("rev")
@click.option("--soft", "mode", flag_value="soft", help="Move the branch only; index and files keep their state.")
@click.option("--mixed", "mode", flag_value="mixed", default=True,
              help="Move the branch and reset the index to REV; files stay (default).")
@click.option("--hard", "mode", flag_value="hard", help="Also rewrite the working tree (discards changes).")
@click.option("--yes", "yes", is_flag=True, help="Allow --hard over uncommitted changes.")
def reset(rev: str, mode: str, yes: bool) -> None:
    """Move the current branch to REV. The old tip stays in `av reflog`, so a reset can be undone."""
    repo_root = ensure_repo()
    _refuse_frozen(repo_root)
    branch, old, new_hash = move_branch_to(repo_root, rev, mode, yes)
    if current_output_mode() == "json":
        emit_json(None, "reset", data={"branch": branch, "from": old, "to": new_hash, "mode": mode})
        return
    click.secho(f"{branch}: {(old or '')[:7] or '(empty)'} -> {new_hash[:7]} ({mode})", fg="green")


def move_branch_to(repo_root, rev: str, mode: str, yes: bool) -> tuple[str, str | None, str]:
    """The guard-free core of `av reset`: returns (branch, old tip, new tip). Callers own the freeze check."""
    from av_engine import refs as _refs

    branch, old = _refs.head_state(repo_root)
    if not branch:
        fail(None, "validation", "HEAD is detached: check out a branch before resetting.")
    new_hash, commit = _commit_of(repo_root, rev)
    tree = commit.get("tree", {})
    idx = Index(repo_root)
    if mode == "hard" and not yes and _collect_dirty_paths(repo_root, idx, tree):
        fail(None, "validation", "--hard would discard uncommitted changes: re-run with --yes.")
    if mode == "hard":
        _materialize_tree(repo_root, _client(repo_root), tree, idx, verify=True)
        (repo_root / ".av" / "merge_state.json").unlink(missing_ok=True)  # like Git: a hard reset ends a merge
        (repo_root / ".av" / "last_conflict.json").unlink(missing_ok=True)
    elif mode == "mixed":
        _reset_index(repo_root, idx, tree)
    _refs.write_ref(repo_root, f"refs/heads/{branch}", new_hash, f"reset: moving to {rev}")
    return branch, old, new_hash


def _reset_index(repo_root, idx, tree: dict) -> None:
    """Points the index at `tree` without touching files: paths whose bytes differ read as modified."""
    new_entries = {}
    for path, entry in tree.items():
        kept = idx.entries.get(path)
        row = {k: v for k, v in entry.items()}
        row["staged"] = False
        if kept is not None and kept.get("hash") == entry.get("hash"):
            row.update({"size": kept.get("size", row.get("size")), "mtime_ns": kept.get("mtime_ns", 0)})
        else:
            row.setdefault("size", 0)
            row["mtime_ns"] = 0  # forces the next `av status` to re-hash and report the change
        new_entries[path] = row
    idx.entries = new_entries
    idx.removed = []
    idx.save()


@click.command("reflog")
@click.argument("ref", required=False, default="HEAD")
@click.option("-n", "--limit", default=30, show_default=True, help="Maximum entries.")
def reflog(ref: str, limit: int) -> None:
    """Show where HEAD (or a branch) has pointed, newest first: the way back after a reset."""
    from av_engine import refs as _refs

    repo_root = ensure_repo()
    name = ref if ref == "HEAD" or ref.startswith("refs/") else f"refs/heads/{ref}"
    entries = _refs.read_reflog(repo_root, name, limit)
    if current_output_mode() == "json":
        emit_json(None, "reflog", data={"ref": name, "entries": entries})
        return
    if not entries:
        click.secho("No reflog entries.", fg="yellow")
    for i, e in enumerate(entries):
        click.echo(f"{e['new'][:7]} {ref}@{{{i}}}: {e['action']}")


@click.command("ls-files")
@click.option("--staged", "staged_only", is_flag=True, help="Entries staged for the next commit.")
@click.option("--modified", "modified_only", is_flag=True, help="Tracked files changed on disk.")
@click.option("--deleted", "deleted_only", is_flag=True, help="Tracked files missing on disk.")
@click.option("--others", "others_only", is_flag=True, help="Untracked, not ignored files.")
@click.option("--ignored", "ignored_only", is_flag=True, help="Files the ignore rules hide.")
def ls_files(staged_only: bool, modified_only: bool, deleted_only: bool, others_only: bool,
             ignored_only: bool) -> None:
    """List tracked files, or only those in one state (same classification as `av status`)."""
    repo_root = ensure_repo()
    idx = Index(repo_root)
    staged, modified, deleted, untracked = compute_status(repo_root, idx)
    if staged_only:
        files = staged
    elif modified_only:
        files = modified
    elif deleted_only:
        files = deleted
    elif others_only:
        files = untracked
    elif ignored_only:
        files = _ignored_files(repo_root)
    else:
        files = list(idx.get_all_entries())
    files = sorted(files)
    if current_output_mode() == "json":
        emit_json(None, "ls-files", data={"files": files})
        return
    for p in files:
        click.echo(p)


def _ignored_files(repo_root) -> list[str]:
    """Files under the repo the ignore rules (or default ignored dirs) exclude from tracking."""
    visible = {p.relative_to(repo_root).as_posix() for p in iter_working_files(repo_root, repo_root=repo_root)}
    hidden = []
    for dirpath, dirnames, names in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in (".av", ".git")]
        for name in names:
            rel = (Path(dirpath) / name).relative_to(repo_root).as_posix()
            if rel not in visible and not name.endswith((".pyc", ".av-pointer")):
                hidden.append(rel)
    return hidden


@click.command("ls-tree")
@click.argument("rev", required=False, default="HEAD")
@click.argument("path", required=False, default="")
@click.option("-r", "recursive", is_flag=True, help="Recurse into directories (the tree is flat, so this lists every file under PATH).")
def ls_tree(rev: str, path: str, recursive: bool) -> None:
    """List the files recorded in a commit's tree (branch, tag, HEAD~N or hash), optionally under PATH."""
    repo_root = ensure_repo()
    commit_hash, commit = _commit_of(repo_root, rev)
    prefix = path.strip("/")
    rows = []
    seen_dirs: set[str] = set()
    for p, e in sorted(commit.get("tree", {}).items()):
        if prefix and not (p == prefix or p.startswith(prefix + "/")):
            continue
        rest = p[len(prefix) + 1:] if prefix and p != prefix else p
        if not recursive and "/" in rest and p != prefix:
            top = (prefix + "/" if prefix else "") + rest.split("/", 1)[0]
            if top not in seen_dirs:
                seen_dirs.add(top)
                rows.append({"path": top, "type": "tree", "size": None, "hash": None})
            continue
        rows.append({"path": p, "type": e.get("type"), "size": e.get("size"), "hash": e.get("hash")})
    if current_output_mode() == "json":
        emit_json(None, "ls-tree", data={"commit": commit_hash, "files": rows})
        return
    for r in rows:
        size = "-" if r["size"] is None else r["size"]
        click.echo(f"{(r['hash'] or '')[:7]:7} {size!s:>10}  {r['path']}{'/' if r['type'] == 'tree' else ''}")

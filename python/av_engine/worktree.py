"""Working-tree operations shared by the CLI and the SDK: rm, unstage, checkout, restore and branches. Restoring goes
through `_materialize_tree` / `materialize_file`, the single restore path."""
from __future__ import annotations

import json
from pathlib import Path

from av_engine import materialize, objects, pathsafe, repo, staging, status
from av_engine.exceptions import AmbiguousCommitHash, MissingObjectError, ReportedValidationError
from av_engine.fsutil import RepoLock, find_commit_file
from av_engine.index import Index


class WorktreeError(ReportedValidationError):
    """A refused operation; `data` is extra machine-readable context for the error envelope."""

    def __init__(self, message: str, data: dict | None = None):
        super().__init__(message)
        self.data = data


def _relative(repo_root: Path, raw) -> str:
    try:
        return Path(raw).resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        raise WorktreeError(f"Path '{raw}' is outside the repository.", {"reason": "path_outside_repo"}) from None


def remove_tracked(repo_root: Path, paths, *, cached: bool = False, force: bool = False) -> list[str]:
    """`av rm`: stages the deletion of every tracked path under PATHS. Nothing changes unless all of them match."""
    with RepoLock(repo_root):
        idx = Index(repo_root)
        selected: set[str] = set()
        for raw in paths:
            prefix = _relative(repo_root, raw)
            matches = {rel for rel in idx.entries if prefix == "." or rel == prefix or rel.startswith(prefix + "/")}
            if not matches:
                raise WorktreeError(f"Path '{raw}' is not tracked.")
            selected |= matches
        if cached and not force:
            # --cached keeps the file, so only an added version that the file no longer holds would be lost.
            gone = sorted(rel for rel in _only_staged(repo_root, idx, selected)
                          if not (repo_root / rel).is_file()
                          or staging.hash_file_safe(str(repo_root / rel)) != idx.entries[rel]["hash"])
            if gone:
                raise WorktreeError(
                    f"The added version of {', '.join(gone[:5])} is in no commit and differs from the file. Commit it "
                    "first, or use --force to drop it. Nothing was removed.",
                    {"dirty_paths": gone[:20], "dirty_count": len(gone)})
        if not (cached or force) and (lost := sorted(
                {*_unrecorded(repo_root, {rel: {} for rel in selected}), *_only_staged(repo_root, idx, selected)})):
            raise WorktreeError(
                f"{len(lost)} file(s) have changes that are in no commit and would be lost: {', '.join(lost[:5])}. "
                "Commit them first, use --cached to keep the files, or --force to delete them. Nothing was removed.",
                {"dirty_paths": lost[:20], "dirty_count": len(lost)})
        for rel_path in sorted(selected):
            idx.stage_removal(rel_path)
            if not cached:
                objects.remove_file_and_pointer(repo_root, rel_path)
        idx.save()
    return sorted(selected)


def _only_staged(repo_root: Path, idx, selected) -> set[str]:
    """Files whose `av add`ed version is in no commit, whatever is on disk now."""
    staged = {rel: idx.entries[rel]["hash"] for rel in selected if idx.entries[rel].get("staged")}
    for commit_file in (repo_root / ".av" / "commits").glob("*.json"):
        if not staged:
            break
        tree = json.loads(commit_file.read_text(encoding="utf-8")).get("tree", {})
        for rel in [rel for rel, digest in staged.items() if tree.get(rel, {}).get("hash") == digest]:
            del staged[rel]
    return set(staged)


def unstage(repo_root: Path, paths=()) -> tuple[list[str], str | None]:
    """`av unstage`: (unstaged paths, reason when there were none). Working-tree files are never touched."""
    with RepoLock(repo_root):
        idx = Index(repo_root)
        staged = idx.get_staged_entries()
        if not staged:
            return [], "nothing_staged"
        if paths:
            wanted = []
            for raw in paths:
                try:
                    rel = str(Path(raw).resolve().relative_to(repo_root)).replace("\\", "/")
                except ValueError:
                    continue
                if rel in staged:
                    wanted.append(rel)
            if not wanted:
                return [], "none_matched"
        else:
            wanted = list(staged.keys())
        head_tree = materialize.resolve_head_tree(repo_root)
        for rel_path in wanted:
            entry = idx.entries[rel_path]
            head_data = head_tree.get(rel_path)
            if head_data:
                # Back to HEAD's data; mtime_ns=0 never matches a real stat, so status reads "modified" again.
                restored = {"hash": head_data["hash"], "size": head_data["size"], "mtime_ns": 0,
                            "type": head_data["type"], "staged": False,
                            "pointer": rel_path + ".av-pointer" if head_data["type"] == "artifact" else None}
                if head_data.get("layers"):
                    restored["layers"] = head_data["layers"]
                idx.entries[rel_path] = restored
            else:
                # Never committed: untracked again. The pointer is add()'s bookkeeping; the real file stays.
                pointer = entry.get("pointer")
                if pointer and (repo_root / pointer).is_file():
                    (repo_root / pointer).unlink()
                del idx.entries[rel_path]
        idx.save()
    return wanted, None


def checkout(repo_root: Path, client, target: str, *, force: bool = False) -> dict:
    """`av checkout`: a branch or any revision. Refuses to overwrite uncommitted changes unless `force`."""
    from av_engine import refs
    from av_engine.refs import RevisionError

    if not force and ((repo_root / ".av" / "last_conflict.json").exists()
                      or (repo_root / ".av" / "merge_state.json").exists()):
        from av_engine import mergeflow

        if mergeflow.in_progress(repo_root):
            raise WorktreeError("A merge is in progress: `av merge --continue` or `av merge --abort` first.")
    heads_dir = repo_root / ".av" / "refs" / "heads"
    commit_hash, ref_name = target, None
    if (heads_dir / target).exists():
        commit_hash = (heads_dir / target).read_text().strip()
        ref_name = target
    else:
        try:
            commit_hash = materialize.resolve_rev(repo_root, target)  # tag, HEAD~N, branch^, short hash
        except RevisionError as exc:
            if exc.reason == "ambiguous_revision":
                raise

    commit_file = None
    try:
        commit_file = find_commit_file(repo_root, commit_hash)
    except AmbiguousCommitHash as exc:
        raise WorktreeError(exc.message) from None
    except FileNotFoundError:
        pass
    commit_data = None
    if commit_file is not None:
        commit_hash = commit_file.stem
        commit_data = json.loads(commit_file.read_text(encoding="utf-8"))
    elif client.server_available():
        commit_file = repo_root / ".av" / "commits" / f"{commit_hash}.json"
        commit_data = client.get_commit(commit_hash)
        if commit_data:
            commit_file.write_text(json.dumps(commit_data), encoding="utf-8")
    if not commit_data:
        raise WorktreeError(f"Commit '{target}' not found.")

    with RepoLock(repo_root):
        idx = Index(repo_root)
        # Checkout overwrites and deletes tracked files: uncommitted edits, and untracked files the target would
        # replace, block it unless the caller says to discard them.
        if not force:
            dirty = materialize._collect_dirty_paths(repo_root, idx, commit_data.get("tree", {}))
            if dirty:
                error = WorktreeError("You have uncommitted changes that would be overwritten by checkout.",
                                      {"dirty_paths": dirty[:20], "dirty_count": len(dirty)})
                error.dirty = dirty
                raise error
        materialize._materialize_tree(repo_root, client, commit_data.get("tree", {}), idx, verify=True)
        refs.set_head(repo_root, f"ref: refs/heads/{ref_name}" if ref_name else commit_hash,
                      f"checkout: moving to {target}")
    return {"target": target, "commit_hash": commit_hash, "branch": ref_name}


def _unrecorded(repo_root: Path, selected: dict[str, dict]) -> list[str]:
    """Files about to be overwritten whose content is in no commit, so overwriting loses it."""
    at_risk = {}
    for rel_path, info in selected.items():
        fpath = repo_root / rel_path
        if fpath.is_file():
            current = staging.hash_file_safe(str(fpath))
            if current != info.get("hash"):
                at_risk[rel_path] = current
    for commit_file in (repo_root / ".av" / "commits").glob("*.json"):
        if not at_risk:
            break
        tree = json.loads(commit_file.read_text(encoding="utf-8")).get("tree", {})
        for rel_path in [rel for rel, digest in at_risk.items() if tree.get(rel, {}).get("hash") == digest]:
            del at_risk[rel_path]
    return sorted(at_risk)


def restore(repo_root: Path, client, source: str, paths, *, force: bool = False) -> dict:
    """`av restore`: only PATHS from a commit; HEAD, the index and other files stay. All or nothing."""
    from av_engine.refs import RevisionError

    try:
        source = materialize.resolve_rev(repo_root, source)
    except RevisionError as exc:
        if exc.reason == "ambiguous_revision":
            raise
    try:
        commit_file = find_commit_file(repo_root, source)
    except AmbiguousCommitHash as exc:
        raise WorktreeError(exc.message) from None
    except FileNotFoundError:
        raise WorktreeError(f"Commit '{source}' not found.") from None
    tree = json.loads(commit_file.read_text(encoding="utf-8")).get("tree", {})

    selected: dict[str, dict] = {}
    for raw in paths:
        prefix = _relative(repo_root, raw)
        matches = {rel: info for rel, info in tree.items()
                   if prefix == "." or rel == prefix or rel.startswith(prefix + "/")}
        if not matches:
            raise WorktreeError(f"Path '{raw}' is not in commit {commit_file.stem[:7]}.")
        selected.update(matches)

    if not client.server_available():
        missing = objects.tree_missing_objects(repo_root, selected, verify=True)
        if missing:
            raise MissingObjectError(
                f"{len(missing)} file(s) can't be restored, their objects are missing or corrupt: "
                f"{', '.join(sorted(missing)[:5])}. Nothing was written.")
    pathsafe.validate_tree_paths(selected)
    if not force and (lost := _unrecorded(repo_root, selected)):
        raise WorktreeError(
            f"{len(lost)} file(s) have changes that are in no commit and would be lost: {', '.join(lost[:5])}. "
            "Commit or `av stash` them first, or re-run with --force to discard them. Nothing was written.",
            {"dirty_paths": lost[:20], "dirty_count": len(lost)})
    for rel_path, info in selected.items():
        objects.materialize_file(repo_root, client, rel_path, info["hash"], info.get("layers", []),
                              info.get("chunks", []), verify=True)
    _refresh_restored_entries(repo_root, selected)
    return {"source": commit_file.stem, "restored": sorted(selected), "count": len(selected)}


def _refresh_restored_entries(repo_root: Path, restored: dict[str, dict]) -> None:
    """Re-stat restored files whose index entry already names the restored hash, so status reads clean afterwards."""
    idx = Index(repo_root)
    touched = False
    for rel, info in restored.items():
        entry = idx.entries.get(rel)
        if entry is None or entry.get("staged") or entry.get("hash") != info["hash"]:
            continue
        st = (repo_root / rel).stat()
        entry["size"], entry["mtime_ns"] = st.st_size, st.st_mtime_ns
        touched = True
    if touched:
        idx.save()


def list_branches(repo_root: Path) -> list[dict]:
    head_path = repo_root / ".av" / "HEAD"
    current = ""
    if head_path.exists():
        head = head_path.read_text().strip()
        if head.startswith("ref: refs/heads/"):
            current = head.split("/")[-1]
    heads = repo_root / ".av" / "refs" / "heads"
    return [{"name": p.name, "current": p.name == current} for p in sorted(heads.iterdir(), key=lambda p: p.name)]


def attach(repo_root: Path, name: str) -> None:
    """Points HEAD at branch `name`, which starts where HEAD already is."""
    from av_engine import refs

    with RepoLock(repo_root):
        if (repo_root / ".av" / "last_conflict.json").exists() or (repo_root / ".av" / "merge_state.json").exists():
            from av_engine import mergeflow

            if mergeflow.in_progress(repo_root):
                (repo_root / ".av" / "refs" / "heads" / name).unlink(missing_ok=True)
                raise WorktreeError("A merge is in progress: `av merge --continue` or `av merge --abort` first.")
        refs.set_head(repo_root, f"ref: refs/heads/{name}", f"checkout: moving to {name}")


def branch_from(repo_root: Path, name: str, start: str, *, force: bool, checkout_to) -> dict:
    """Creates `name` at `start` and checks it out; a refused checkout leaves no branch behind."""
    from av_engine.refs import RevisionError

    try:
        commit_hash = materialize.resolve_rev(repo_root, start)
    except RevisionError as exc:
        raise WorktreeError(f"Commit '{start}' not found." if exc.reason != "ambiguous_revision" else str(exc)) from None
    if not (repo_root / ".av" / "commits" / f"{commit_hash}.json").exists():
        raise WorktreeError(f"Commit '{start}' not found.")
    create_branch(repo_root, name, commit_hash)
    try:
        return checkout_to(repo_root, name, force)
    except BaseException:
        delete_branch(repo_root, name, force=True)
        raise


def stage_tracked(repo_root: Path, idx) -> None:
    """`av commit -a`: stages every changed or deleted tracked file."""
    from av_engine import attributes

    threshold = repo.load_config(repo_root).get("lfs_threshold_mb", 50) * 1024 * 1024
    rules = attributes.load_attributes(repo_root)
    _, modified, deleted, _ = status.compute_status(repo_root, idx)
    for rel in sorted(modified):
        staging.stage_one_file(repo_root, idx, threshold, repo_root / rel, rel, attributes.flags_for(rules, rel))
    for rel in sorted(deleted):
        idx.stage_removal(rel)
        objects.remove_file_and_pointer(repo_root, rel)
    idx.save()


def create_branch(repo_root: Path, name: str, start: str | None = None) -> str | None:
    """Creates branch `name` at `start` or HEAD; returns the commit it starts at (None before the first commit)."""
    from av_engine import refs

    head_path = repo_root / ".av" / "HEAD"
    commit_hash = ""
    if head_path.exists():
        head = head_path.read_text().strip()
        if head.startswith("ref: "):
            ref_path = repo_root / ".av" / head.split(": ")[1]
            if ref_path.exists():
                commit_hash = ref_path.read_text().strip()
        else:
            commit_hash = head
    commit_hash = start or commit_hash
    try:
        refs.validate_ref_name(name)
    except ValueError as exc:
        raise WorktreeError(str(exc)) from None
    if "/" in name:
        raise WorktreeError(f"invalid branch name '{name}': branches are flat (no '/'); tags may use '/'")
    heads = repo_root / ".av" / "refs" / "heads"
    if (heads / name).exists():
        raise WorktreeError(f"branch '{name}' already exists")
    if commit_hash:
        refs.write_ref(repo_root, f"refs/heads/{name}", commit_hash, f"branch: created from {commit_hash[:7]}")
    else:
        heads.mkdir(parents=True, exist_ok=True)
        (heads / name).write_text("")
    return commit_hash or None


def delete_branch(repo_root: Path, name: str, *, force: bool = False) -> str | None:
    """Deletes the local branch `name`; returns the commit it pointed at. Refuses the checked-out branch and,
    without `force`, one whose commits the current branch doesn't have. The commits themselves stay."""
    from av_engine import journal
    from av_engine.handoff import load_commit

    journal.checkpoint(repo_root)
    found = {b["name"]: b["current"] for b in list_branches(repo_root)}
    if name not in found:
        raise WorktreeError(f"no branch '{name}'")
    if found[name]:
        raise WorktreeError(f"'{name}' is checked out: switch to another branch first")
    ref_file = repo_root / ".av" / "refs" / "heads" / name
    tip = ref_file.read_text(encoding="utf-8").strip()
    if tip and not force:
        from av_engine.handoff import resolve_head

        seen, todo = set(), [resolve_head(repo_root)[1]]
        while todo:
            commit_hash = todo.pop()
            if not commit_hash or commit_hash in seen:
                continue
            seen.add(commit_hash)
            commit = load_commit(repo_root, commit_hash) or {}
            todo.extend(commit.get("parents") or [commit.get("parent_hash")])
        if tip not in seen:
            raise WorktreeError(f"'{name}' has commits the current branch doesn't (tip {tip[:7]}): merge it first, "
                                "or use --force")
    ref_file.unlink()
    (repo_root / ".av" / "logs" / "refs" / "heads" / name).unlink(missing_ok=True)
    return tip or None

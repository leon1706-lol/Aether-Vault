"""Resolving a conflicting merge file by file: `av merge --resolve PATH --ours|--theirs`, then `--continue`
(or `--abort`). State lives in `.av/merge_state.json`; the conflict report names the two sides."""
from __future__ import annotations

import json
from pathlib import Path

from . import core
from .exceptions import ReportedValidationError
from .fsutil import RepoLock, atomic_write_json
from .index import Index
from .merge import find_merge_base, three_way_tree_merge
from .sync import load_local_commit


class MergeFlowError(ReportedValidationError):
    reason = "merge_state"


def _state_path(repo_root: Path) -> Path:
    return repo_root / ".av" / "merge_state.json"


def _head_tip(repo_root: Path) -> tuple[str, str]:
    head = (repo_root / ".av" / "HEAD").read_text().strip()
    if not head.startswith("ref: refs/heads/"):
        raise MergeFlowError("HEAD is detached: check out the branch you were merging into.")
    branch = head.split("refs/heads/", 1)[1]
    ref = repo_root / ".av" / "refs" / "heads" / branch
    return branch, ref.read_text().strip() if ref.exists() else ""


def _sides(repo_root: Path, ours: str, theirs: str) -> tuple[dict, dict, dict, list[str]]:
    """(ours tree, theirs tree, auto-merged tree, conflicting paths)."""
    def tree(commit_hash):
        return (load_local_commit(repo_root, commit_hash) or {}).get("tree", {}) if commit_hash else {}

    base = find_merge_base(lambda h: load_local_commit(repo_root, h), ours, theirs)
    ours_tree, theirs_tree = tree(ours), tree(theirs)
    merged, conflicts = three_way_tree_merge(tree(base), ours_tree, theirs_tree)
    return ours_tree, theirs_tree, merged, conflicts


def load_state(repo_root: Path) -> dict:
    """The merge in progress, started from the last conflict report when nothing has been resolved yet."""
    path = _state_path(repo_root)
    report = repo_root / ".av" / "last_conflict.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if state is None:
            found = json.loads(report.read_text(encoding="utf-8"))
            state = {key: found[key] for key in ("target", "branch", "ours", "theirs")}
            state["resolutions"] = {}
    except FileNotFoundError:
        raise MergeFlowError("No conflicting merge to resolve: run `av merge <branch>` first.") from None
    except (ValueError, KeyError):
        raise MergeFlowError("The merge state cannot be read; run `av merge --abort` and merge again.") from None
    branch, tip = _head_tip(repo_root)
    if (branch, tip) != (state["branch"], state["ours"]):
        raise MergeFlowError(f"The merge of {state['target']} was started on {state['branch']} at {state['ours'][:7]}; "
                             "that is no longer the current branch tip. Run `av merge --abort`.")
    return state


def _dirty_besides(repo_root: Path, resolved, theirs_tree: dict) -> list[str]:
    idx = Index(repo_root)
    found = core._collect_dirty_paths(repo_root, idx, theirs_tree)  # untracked files the merge would replace too
    return [p for p in found if p not in resolved]


def in_progress(repo_root: Path) -> dict | None:
    """{target, unresolved} of the merge waiting for a decision, or None."""
    try:
        state = load_state(repo_root)
    except (MergeFlowError, OSError):
        return None
    conflicts = _sides(repo_root, state["ours"], state["theirs"])[3]
    staged = _by_hand(Index(repo_root), conflicts)
    return {"target": state["target"],
            "unresolved": [p for p in conflicts if p not in state["resolutions"] and p not in staged]}


def _by_hand(idx: Index, conflicts) -> dict[str, dict | None]:
    """Conflicting files settled with `av add` or `av rm`: the staged version is the resolution."""
    found: dict[str, dict | None] = {}
    for rel in conflicts:
        entry = idx.entries.get(rel)
        if rel in idx.removed:
            found[rel] = None
        elif entry and entry.get("staged"):
            found[rel] = {key: entry[key] for key in ("hash", "size", "type", "layers", "chunks") if entry.get(key)}
    return found


def _refuse_to_lose(repo_root: Path, about_to_write: dict[str, dict | None], force: bool, hint: str) -> None:
    """Raises when a file this step would overwrite holds content that is in no commit."""
    from .worktree import _unrecorded

    lost = [] if force else _unrecorded(repo_root, {rel: entry or {} for rel, entry in about_to_write.items()})
    if lost:
        raise MergeFlowError(f"{', '.join(lost[:5])}: edits that are in no commit would be lost. {hint} "
                             "--force overwrites them. Nothing was written.")


def _put(repo_root: Path, client, rel_path: str, entry: dict | None) -> None:
    if entry is None:
        core.remove_file_and_pointer(repo_root, rel_path)
        return
    core.materialize_file(repo_root, client, rel_path, entry["hash"], entry.get("layers", []),
                          entry.get("chunks", []), verify=True)


def resolve(repo_root: Path, client, path: str, side: str, *, force: bool = False) -> dict:
    """Writes `side`'s version of one conflicting file into the working tree and records the choice."""
    from . import sync

    with RepoLock(repo_root):
        state = load_state(repo_root)
        ours_tree, theirs_tree, _, conflicts = _sides(repo_root, state["ours"], state["theirs"])
        rel = path.replace("\\", "/")
        if rel not in conflicts:
            absolute = Path(path).resolve()
            rel = absolute.relative_to(repo_root).as_posix() if absolute.is_relative_to(repo_root) else rel
        if rel not in conflicts:
            raise MergeFlowError(f"'{path}' is not one of the conflicting files: {', '.join(conflicts)}")
        dirty = _dirty_besides(repo_root, set(state["resolutions"]) | set(conflicts), theirs_tree)
        if dirty:
            raise MergeFlowError(f"Commit or stash your other changes first: {', '.join(dirty[:5])}")
        entry = (ours_tree if side == "ours" else theirs_tree).get(rel)
        _refuse_to_lose(repo_root, {rel: entry}, force, "To keep your own version, `av add` it and continue.")
        if entry is not None:
            sync.ensure_objects_local(repo_root, client, {rel: entry})
        _unstage(repo_root, rel)  # an earlier `av add` would otherwise outrank this choice
        _put(repo_root, client, rel, entry)
        state["resolutions"][rel] = side
        atomic_write_json(_state_path(repo_root), state)
    return {"path": rel, "side": side, "remaining": [p for p in conflicts if p not in state["resolutions"]]}


def _unstage(repo_root: Path, rel: str) -> None:
    from .worktree import unstage

    idx = Index(repo_root)
    if rel in idx.removed:
        idx.removed.remove(rel)
        ours = core.resolve_head_tree(repo_root).get(rel)
        if ours:  # tracked again; mtime 0 so the next status compares it
            pointer = rel + ".av-pointer" if ours.get("type") == "artifact" else None
            idx.entries[rel] = {**ours, "mtime_ns": 0, "staged": False, "pointer": pointer}
        idx.save()
    elif idx.entries.get(rel, {}).get("staged"):
        unstage(repo_root, [str(repo_root / rel)])


def resolved_tree(repo_root: Path, *, force: bool = False) -> tuple[dict, dict]:
    """(state, the complete merged tree) once every conflict has a choice; for `--continue`."""
    state = load_state(repo_root)
    ours_tree, theirs_tree, merged, conflicts = _sides(repo_root, state["ours"], state["theirs"])
    by_hand = _by_hand(Index(repo_root), conflicts)
    remaining = [p for p in conflicts if p not in state["resolutions"] and p not in by_hand]
    if remaining:
        raise MergeFlowError(f"Still conflicting: {', '.join(remaining)}. "
                             "Use `av merge --resolve PATH --ours` or `--theirs`, or edit the file and `av add` it.")
    dirty = _dirty_besides(repo_root, set(conflicts), theirs_tree)
    if dirty:
        raise MergeFlowError(f"Commit or stash your other changes first: {', '.join(dirty[:5])}")
    chosen = {rel: (ours_tree if side == "ours" else theirs_tree).get(rel)
              for rel, side in state["resolutions"].items()}
    chosen.update(by_hand)
    _refuse_to_lose(repo_root, chosen, force, "`av add` the file to merge your edited version.")
    state["resolutions"].update(dict.fromkeys(by_hand, "hand"))
    for rel, entry in chosen.items():
        if entry is None:
            merged.pop(rel, None)
        else:
            merged[rel] = entry
    return state, merged


def clear(repo_root: Path) -> None:
    _state_path(repo_root).unlink(missing_ok=True)
    (repo_root / ".av" / "last_conflict.json").unlink(missing_ok=True)


def _note_unchanged(repo_root: Path, paths) -> None:
    """Records the new size and time of files put back to what the index says, so they do not read as modified."""
    idx = Index(repo_root)
    for rel in paths:
        entry, on_disk = idx.entries.get(rel), repo_root / rel
        if entry and on_disk.is_file() and core.hash_file_safe(str(on_disk)) == entry["hash"]:
            meta = on_disk.stat()
            entry["size"], entry["mtime_ns"] = meta.st_size, meta.st_mtime_ns
    idx.save()


def abort(repo_root: Path, client, *, force: bool = False) -> dict:
    """Puts every resolved file back to this branch's version and forgets the merge."""
    from . import sync

    with RepoLock(repo_root):
        path = _state_path(repo_root)
        report = repo_root / ".av" / "last_conflict.json"
        if not path.exists() and not report.exists():
            raise MergeFlowError("No merge to abort.")
        restored: list[str] = []
        if path.exists():
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
                ours_tree = (load_local_commit(repo_root, state["ours"]) or {}).get("tree", {})
                _refuse_to_lose(repo_root, {rel: ours_tree.get(rel) for rel in state["resolutions"]}, force,
                                "Copy them elsewhere first, or")
                for rel in state["resolutions"]:
                    if ours_tree.get(rel) is not None:
                        sync.ensure_objects_local(repo_root, client, {rel: ours_tree[rel]})
                    _put(repo_root, client, rel, ours_tree.get(rel))
                    restored.append(rel)
            except (ValueError, KeyError):
                pass  # unreadable state: dropping it is all there is to do
        clear(repo_root)
        _note_unchanged(repo_root, restored)
    return {"aborted": True, "restored": sorted(restored)}

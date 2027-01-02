"""THE single restore path: every working-tree write goes through `_materialize_tree()`."""
from __future__ import annotations

from typing import TYPE_CHECKING
import json
import os
import stat
from pathlib import Path

import click

from av_core.outputmode import current_output_mode
from av_engine.index import Index
from av_engine.pathsafe import ensure_parent_dirs, validate_tree_paths
from .exceptions import MissingObjectError, PathInTheWayError, UnsafePathError, ValidationError
from .objects import materialize_file, remove_file_and_pointer, tree_missing_objects
from .staging import _Touched, compare_meta_safe, get_file_meta_safe, hash_file_safe

if TYPE_CHECKING:
    from av_engine.client import VaultClient


def resolve_rev(repo_root: Path, rev: str) -> str:
    """THE revision resolver: full commit hash for `HEAD`, a branch, a tag or a (short)
    hash, each with `~N`/`^`/`^N`. Raises `RevisionError` (exit 15, candidates attached)."""
    from av_engine.refs import resolve_rev as _resolve

    return _resolve(repo_root, rev)


def resolve_head_tree(repo_root: Path) -> dict:
    """Reads the current HEAD commit's tree (rel_path -> {hash, size, type, layers}), or {}
    if there are no commits yet. Normalizes the legacy {"code":..., "artifacts":...} shape
    (see `checkout()`) into the unified flat shape so callers only handle one format.
    """
    head_path = repo_root / ".av" / "HEAD"
    if not head_path.exists():
        return {}
    head_content = head_path.read_text().strip()
    if head_content.startswith("ref: "):
        ref_path = repo_root / ".av" / head_content.split(": ", 1)[1]
        commit_hash = ref_path.read_text().strip() if ref_path.exists() else ""
    else:
        commit_hash = head_content
    if not commit_hash:
        return {}

    commit_file = repo_root / ".av" / "commits" / f"{commit_hash}.json"
    if not commit_file.exists():
        return {}
    with open(commit_file, "r") as f:
        commit_data = json.load(f)

    tree = commit_data.get("tree", {})
    if "code" in tree or "artifacts" in tree:
        normalized = {}
        for rel_path, h in tree.get("code", {}).items():
            normalized[rel_path] = {"hash": h, "size": 0, "type": "code", "layers": []}
        for rel_path, artifact in tree.get("artifacts", {}).items():
            normalized[rel_path] = {
                "hash": artifact["hash"], "size": artifact["size"],
                "type": "artifact", "layers": artifact.get("layers", []),
            }
        return normalized
    return tree


def _collect_dirty_paths(repo_root: Path, idx: Index, target_tree: dict | None = None) -> list[str]:
    """Tracked paths whose working-tree state would be lost by a tree switch — deleted from
    disk, staged-but-uncommitted, or stat-different from the index. Shared by `checkout`,
    `av pull`, and `av merge` so all three refuse destructive switches under exactly the
    same conditions. Given `target_tree`, also lists untracked files that tree would overwrite
    with different content.
    """
    dirty: list[str] = []
    for rel_path, info in (target_tree or {}).items():
        fpath = repo_root / rel_path
        if rel_path not in idx.entries and fpath.is_file() and hash_file_safe(str(fpath)) != info.get("hash"):
            dirty.append(rel_path)
    touched = _Touched(repo_root)
    for rel_path, entry in idx.entries.items():
        fpath = repo_root / rel_path
        if not fpath.exists():
            dirty.append(rel_path)
        elif entry.get("staged") or not (
            compare_meta_safe(str(fpath), entry["size"], entry["mtime_ns"]) or touched.same(rel_path, entry)
        ):
            dirty.append(rel_path)
    touched.save()
    return dirty


def _clear_the_way(repo_root: Path, old_paths, tree: dict) -> None:
    """Where a file and a folder trade places: refuses while something that is not being replaced is in the way,
    otherwise removes the old tracked files first. Nothing changes when it refuses."""
    gone = set(old_paths) - set(tree)
    blocked: set[str] = set()
    first: set[str] = set()
    parents: dict[str, bool] = {}
    for rel_path in tree:
        cut = rel_path.find("/")
        while cut != -1:
            parent = rel_path[:cut]
            if parent not in parents:
                parents[parent] = (repo_root / parent).is_file()
            if parents[parent]:
                (first if parent in gone else blocked).add(parent)
                break
            cut = rel_path.find("/", cut + 1)
        target = repo_root / rel_path
        if target.is_dir():
            for found in target.rglob("*"):
                if not found.is_dir():
                    inside = found.relative_to(repo_root).as_posix()
                    if inside.removesuffix(".av-pointer") in gone:
                        first.add(inside.removesuffix(".av-pointer"))
                    else:
                        blocked.add(inside)
    if blocked:
        raise PathInTheWayError(
            f"Move these out of the way first, they are where the other version needs a file or folder: "
            f"{', '.join(sorted(blocked)[:5])}. The working tree was not touched.")
    for rel_path in first:
        remove_file_and_pointer(repo_root, rel_path)


def merge_blockers(repo_root: Path, idx: Index, ours: dict, result: dict, theirs: dict,
                   extra: set[str] | None = None) -> tuple[list[str], set[str]]:
    """(paths that stop a merge from `ours` to `result`, locally changed paths it leaves alone). As in Git, only a
    staged change or an edit to a file the merge itself changes is in the way."""
    changed = {p for p in {*ours, *result} if (ours.get(p) or {}).get("hash") != (result.get(p) or {}).get("hash")}
    changed |= extra or set()
    dirty = set(_collect_dirty_paths(repo_root, idx, theirs))
    staged = {rel for rel, entry in idx.entries.items() if entry.get("staged")} | set(idx.removed)
    blocked = staged | (dirty & changed)
    return sorted(blocked), dirty - blocked


def _unchanged_paths(repo_root: Path, entries: dict, tree: dict) -> set[str]:
    """Paths whose file already holds what `tree` wants: the index names the same hash, nothing is staged, and a regular
    file has the size and time the index recorded for it. The same rule `status` calls clean."""
    unchanged = set()
    for rel_path, info in tree.items():
        entry = entries.get(rel_path)
        if not entry or entry.get("staged") or entry.get("hash") != info.get("hash"):
            continue
        try:
            found = os.lstat(repo_root / rel_path)
        except OSError:
            continue
        if stat.S_ISREG(found.st_mode) and found.st_size == entry.get("size") and found.st_mtime_ns == entry.get("mtime_ns"):
            unchanged.add(rel_path)
    return unchanged


def _materialize_tree(repo_root: Path, client: "VaultClient", tree: dict, idx: Index, verify: bool = False,
                      keep: set[str] | None = None) -> None:
    """Makes the index and the working tree match a flat commit tree. The one shared
    restore path behind `checkout`, `av clone`, and `av pull`: replaces idx.entries,
    writes the files that differ, deletes working files the tree no longer contains, then
    re-stats every entry and clears its staged flag so `av status` reads clean immediately after."""
    import shutil  # V1.6.0 (WS2.1): checkout/clone/pull-only -- never status/add.
    # Every path comes from a remote or stored commit: check them all before anything is downloaded or written.
    validate_tree_paths(tree.get("code", {}) if "code" in tree or "artifacts" in tree else tree)
    validate_tree_paths(tree.get("artifacts", {}))
    unchanged: set[str] = set()
    if "code" not in tree and "artifacts" not in tree:
        # Fail closed: every object must be local and sound before the first working-tree write, so a restore either
        # completes or leaves the tree exactly as it was.
        server_up = not getattr(client, "locked", False) and client.server_available()
        if server_up:
            from av_engine import sync as _sync

            try:
                _sync.ensure_objects_local(repo_root, client, tree)
            except ValidationError as exc:
                raise click.ClickException(str(exc))
        unchanged = _unchanged_paths(repo_root, idx.entries, tree)
        # Only what will be written is hashed; an object that is gone stops the switch either way.
        missing = (tree_missing_objects(repo_root, {p: i for p, i in tree.items() if p not in unchanged}, verify=verify)
                   + tree_missing_objects(repo_root, {p: tree[p] for p in unchanged}))
        if missing:
            why = "the server is unreachable" if not server_up else "the server could not supply them"
            raise MissingObjectError(
                f"{len(missing)} file(s) can't be restored, their objects are missing or corrupt and {why}: "
                f"{', '.join(sorted(missing)[:5])}. The working tree was not touched."
            )
        _clear_the_way(repo_root, idx.entries, tree)
    old_entries = dict(idx.entries)
    idx.entries.clear()
    idx.removed = []

    if "code" in tree or "artifacts" in tree:
        for rel_path, h in tree.get("code", {}).items():
            idx.add_entry(rel_path, h, 0, 0, "code", auto_save=False)
        for rel_path, artifact in tree.get("artifacts", {}).items():
            h = artifact["hash"]
            size = artifact["size"]
            pointer = artifact.get("pointer")
            idx.add_entry(rel_path, h, size, 0, "artifact", pointer, auto_save=False)
            if pointer:
                obj_path = repo_root / ".av" / "objects" / h[:2] / h[2:]
                dest = ensure_parent_dirs(repo_root, rel_path)
                if obj_path.exists():
                    from av_engine import objstore

                    objstore.copy_raw(obj_path, dest)
                elif client.server_available():
                    if current_output_mode() != "json":  # progress line; never inside a JSON envelope
                        click.echo(f"Downloading {rel_path}...")
                    if client.download_object(h, dest):
                        obj_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(dest, obj_path)
    else:
        # The preflight above made every object local (one batched round trip), so nothing below downloads.
        for rel_path, info in tree.items():
            if keep and rel_path in keep and rel_path in old_entries:
                idx.entries[rel_path] = old_entries[rel_path]  # the local edit stays, and still reads as one
                continue
            h = info["hash"]
            size = info.get("size", 0)
            file_type = info.get("type", "file")
            layers = info.get("layers", [])
            chunks = info.get("chunks", [])
            pointer = rel_path + ".av-pointer" if file_type == "artifact" else None

            idx.add_entry(rel_path, h, size, 0, file_type, pointer, auto_save=False)
            if layers:
                idx.entries[rel_path]["layers"] = layers
            if chunks:
                idx.entries[rel_path]["chunks"] = chunks
            if info.get("blocks"):
                idx.entries[rel_path]["blocks"] = info["blocks"]

            # Restore every tracked file's content from the CAS, not just artifacts --
            # `code` files are written to .av/objects by `add()` too, so an older commit's
            # code must be materialized here the same way.
            if rel_path not in unchanged:
                materialize_file(repo_root, client, rel_path, h, layers, chunks, verify=verify)

    for rel_path in old_entries:
        if rel_path not in idx.entries:
            try:
                remove_file_and_pointer(repo_root, rel_path)
            except UnsafePathError:
                continue  # an old index entry that names a path outside the repo is dropped, never deleted

    # Record the real on-disk size/mtime for every materialized file and clear the staged
    # flag, so `av status` reports a clean tree right after checkout.
    for rel_path, entry in idx.entries.items():
        fpath = repo_root / rel_path
        if fpath.exists() and not (keep and rel_path in keep):
            m = get_file_meta_safe(str(fpath))
            entry["size"] = m["size"]
            entry["mtime_ns"] = m["mtime_ns"]
        entry["staged"] = False

    idx.save()

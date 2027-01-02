"""Shelving uncommitted changes and bringing them back."""
from __future__ import annotations

import datetime
import json
import uuid
from pathlib import Path

from av_core.errors import AVError
from av_engine import worktree
from av_engine.callsite import repository
from av_engine.fsutil import atomic_write_json
from av_engine.index import Index
from av_engine.materialize import resolve_head_tree
from av_engine.objects import materialize_file, remove_file_and_pointer
from av_engine.pathsafe import validate_tree_paths
from av_engine.repo import load_config, resolve_remote
from av_engine.staging import get_file_meta_safe, hash_file_safe, stage_one_file
from av_engine.status import compute_status

from .. import contracts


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
            raise AVError("validation", "A merge is in progress: `av merge --continue` or `av merge --abort` first.")


def push(request: contracts.StashPush, context) -> dict:
    from av_engine.client import VaultClient  # when called: a program may replace it

    repo_root = repository(context)
    _refuse_during_merge(repo_root)
    idx = Index(repo_root)
    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024

    staged, modified, deleted, untracked = compute_status(repo_root, idx)
    removed = list(idx.removed)  # `av rm`: a staged deletion
    # Pointer files are av's own bookkeeping next to an artifact, never something to shelve.
    new_files = sorted(p for p in untracked if p not in removed and not p.endswith(".av-pointer")) \
        if request.include_untracked else []

    dirty_paths = staged + [rel for rel in modified if rel not in staged]
    if not (dirty_paths or deleted or removed or new_files):
        return {"stashed": False, "reason": "nothing_to_stash", "skipped_deleted": []}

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
        "message": request.message,
        "entries": stash_entries,
    })
    return {"stashed": True, "id": stash_id, "file_count": len(stash_entries), "skipped_deleted": []}


def _apply_deletion(repo_root, client, idx, entry: dict) -> None:
    """Deletes the file again; `av rm` is staged again, and a `rm --cached` file comes back as it was."""
    rel_path = entry["rel_path"]
    if kept := entry.get("kept"):
        materialize_file(repo_root, client, rel_path, kept["hash"], kept.get("layers") or [], kept.get("chunks") or [])
    elif not entry.get("on_disk"):
        remove_file_and_pointer(repo_root, rel_path)
    if entry["was_staged"] and rel_path in idx.entries:
        idx.stage_removal(rel_path)


def apply(request: contracts.StashApply, context) -> dict:
    """The newest stash, or the named one; `delete_after` removes it once it is back."""
    from av_engine.client import VaultClient  # when called: a program may replace it

    repo_root = repository(context)
    _refuse_during_merge(repo_root)
    stash_file = _resolve_stash_file(repo_root, request.stash_id)
    if stash_file is None:
        return {"applied": False, "reason": "not_found"}

    with open(stash_file, "r") as f:
        record = json.load(f)

    cfg = load_config(repo_root)
    client = VaultClient(*resolve_remote(repo_root, cfg))
    idx = Index(repo_root)
    head_tree = resolve_head_tree(repo_root)  # only needed for was_staged=False entries below

    validate_tree_paths(entry["rel_path"] for entry in record["entries"])
    stashed = {entry["rel_path"]: {"hash": entry.get("hash")} for entry in record["entries"]}
    if not request.force and (lost := worktree._unrecorded(repo_root, stashed)):
        raise AVError("validation",
             f"{len(lost)} file(s) have changes that are in no commit and would be lost: {', '.join(lost[:5])}. "
             "Commit them first, or re-run with --force to discard them. Nothing was written; the stash is kept.",
             {"dirty_paths": lost[:20]})
    if not request.force and (newer := _changed_since_stash(repo_root, record["entries"])):
        raise AVError("validation",
             f"{len(newer)} file(s) were changed since they were stashed: {', '.join(newer[:5])}. --force replaces them "
             "with the stashed version (the newer one stays in history). Nothing was written; the stash is kept.",
             {"dirty_paths": newer[:20]})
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

    if request.delete_after:
        stash_file.unlink()
    return {"applied": True, "id": stash_file.stem, "restored_count": len(record["entries"]),
            "deleted": request.delete_after}


def _record(path: Path) -> dict:
    with open(path, "r") as handle:
        return json.load(handle)


def listing(request: contracts.Nothing, context) -> dict:
    stashes = []
    for path in _list_stash_files(repository(context)):
        record = _record(path)
        stashes.append({"id": path.stem, "created_at": record["created_at"], "branch": record.get("branch"),
                        "message": record.get("message"), "file_count": len(record["entries"])})
    return {"stashes": stashes}


def drop(request: contracts.StashDrop, context) -> dict:
    stash_file = _resolve_stash_file(repository(context), request.stash_id)
    if stash_file is None:
        return {"dropped": False, "reason": "not_found"}
    stash_file.unlink()
    return {"dropped": True, "id": stash_file.stem}

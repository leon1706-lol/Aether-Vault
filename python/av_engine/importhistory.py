"""Writing imported history (migrations) as commits."""
from __future__ import annotations

import contextlib
import json
import os
import re as _re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from av_engine.pathsafe import validate_tree_paths
from .commitpath import _finalize_commit
from .exceptions import ValidationError
from .fsutil import RepoLock, atomic_write_json, atomic_write_text, replaying
from .repo import load_config, resolve_remote
from .staging import _compute_stage_result
from .treecommit import _MemoryIndex


@dataclass(frozen=True)
class Content:
    """File content named by the source. `open` is only called when this `key` has not been stored yet."""

    key: str
    open: Callable[[], Path]


@dataclass(frozen=True)
class ImportedCommit:
    """One revision of another tool. `changes` are against the first parent, as in `commit_tree_changes`; a value may
    also be `Content`. `timestamp` carries a time zone."""

    source_id: str
    parents: tuple[str, ...]
    changes: dict
    author: str
    timestamp: str
    message: str
    imported_from: dict
    tags: tuple = ()
    metrics: dict = field(default_factory=dict)


IMPORT_BATCH = 200


def import_history(repo_root: Path, revisions, *, migration_id: str, result_sink=None, known=None) -> dict[str, str]:
    """Writes `revisions` (parents first) as commits and returns source id -> commit hash. The index, the working tree,
    the branches and the registry are not touched: the caller sets `refs/migrations/<id>/*`. The same input gives the
    same hashes, so a run that was stopped is simply repeated. `result_sink(source_id, commit_hash)` per revision."""
    import datetime as _dt

    if not _re.fullmatch(r"mig_[0-9a-f]{8}", migration_id):
        raise ValidationError(f"invalid migration id '{migration_id}'")
    folder = repo_root / ".av" / "migrations" / migration_id
    pieces = folder / "history"
    with RepoLock(repo_root):
        pieces.mkdir(parents=True, exist_ok=True)
        cfg = load_config(repo_root)
        _restore_imported(repo_root, pieces)
        from av_engine.attributes import flags_for, load_attributes
        from av_engine.client import VaultClient

        client = VaultClient(*resolve_remote(repo_root, cfg))  # never used: a batched commit sends nothing
        rules, idx = load_attributes(repo_root), _MemoryIndex(repo_root, {})
        threshold_bytes = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
        stored: dict[tuple, dict] = {}
        trees: OrderedDict[str, dict] = OrderedDict()
        hashes: dict[str, str] = {}
        batch: list = []

        def tree_of(commit_hash: str) -> dict:
            if commit_hash not in trees:
                _flush_imported(repo_root, pieces, batch)
                from av_engine import sync as _sync

                trees[commit_hash] = _sync.load_local_commit(repo_root, commit_hash)["tree"]
            trees.move_to_end(commit_hash)
            while len(trees) > 32:
                trees.popitem(last=False)
            return trees[commit_hash]

        for revision in revisions:
            if revision.source_id in hashes:
                raise ValidationError(f"revision {revision.source_id} comes twice")
            if known and revision.source_id in known:
                hashes[revision.source_id] = known[revision.source_id]
                continue
            try:
                parents = [hashes[parent] for parent in revision.parents]
            except KeyError as exc:
                raise ValidationError(f"revision {revision.source_id} comes before its parent {exc.args[0]}") from None
            when = _dt.datetime.fromisoformat(revision.timestamp.replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValidationError(f"revision {revision.source_id}: the time has no time zone")
            tree = dict(tree_of(parents[0])) if parents else {}
            changed: set[str] = set()
            for rel, value in revision.changes.items():
                validate_tree_paths([rel])
                if value is None:
                    tree.pop(rel, None)
                    continue
                if isinstance(value, dict):  # a tree entry taken over as it is (a rename or another parent's file)
                    tree[rel] = dict(value["__entry__"])
                    continue
                kind, flags = idx.classify_file(rel), flags_for(rules, rel)
                key = (value.key, kind, tuple(sorted(flags))) if isinstance(value, Content) else None
                entry = stored.get(key) if key else None
                if entry is None:
                    source = Path(value.open() if isinstance(value, Content) else value)
                    found = _compute_stage_result(repo_root, threshold_bytes, source, rel, kind, None, flags,
                                                  write_pointer=False)
                    if found is None:
                        raise ValidationError(f"{rel} is a pointer file, not content")
                    entry = {"hash": found["hash"], "size": found["size"], "type": found["file_type"],
                             "layers": found["layers"], "chunks": found["chunks"],
                             **({"blocks": found["blocks"]} if found.get("blocks") else {})}
                    if key:
                        stored[key] = entry
                tree[rel] = entry
                changed.add(rel)
            commit_data = {
                "parents": parents, "author": revision.author, "timestamp": when.astimezone(_dt.timezone.utc).isoformat(),
                "message": revision.message, "tree": tree, "tags": list(revision.tags), "metrics": dict(revision.metrics),
                "project_id": cfg["project_id"], "project_name": cfg["project_name"],
                "imported_from": dict(revision.imported_from, migration=migration_id),
            }
            commit_hash = _finalize_commit(
                repo_root, cfg, client, commit_data=commit_data, tree=tree, ref_path=None, head_path=repo_root / ".av" / "HEAD",
                idx=idx, changed_paths=changed, batch=batch,
            )
            hashes[revision.source_id] = commit_hash
            trees[commit_hash] = tree
            if len(batch) >= IMPORT_BATCH:
                _flush_imported(repo_root, pieces, batch)
            if result_sink is not None:
                result_sink(revision.source_id, commit_hash)
        _flush_imported(repo_root, pieces, batch)
        _settle_imported(repo_root, folder)
    return hashes


def imported_commits(repo_root: Path, migration_id: str) -> list[str]:
    """The commits this migration added to the repository (not those that were there before): what a rollback removes."""
    folder = repo_root / ".av" / "migrations" / migration_id
    found: list[str] = []
    done = folder / "created.txt"
    if done.is_file():
        found += done.read_text(encoding="utf-8").split()
    for piece in sorted((folder / "history").glob("*.jsonl")) if (folder / "history").is_dir() else []:
        found += _piece_hashes(piece)
    return list(dict.fromkeys(found))


def _piece_hashes(piece: Path) -> list[str]:
    """Only the hashes: the commits of a long history, held all at once, take gigabytes."""
    return [commit["hash"] for commit in _read_piece(piece)]


def _read_piece(piece: Path) -> list[dict]:
    """The commits of one batch file; a torn last line is left out (its batch is simply imported again)."""
    commits = []
    for line in piece.read_bytes().splitlines():
        try:
            commit = json.loads(line)
        except ValueError:
            break
        if not isinstance(commit, dict) or not _re.fullmatch(r"[0-9a-f]{64}", str(commit.get("hash"))):
            break
        commits.append(commit)
    return commits


def _write_imported(repo_root: Path, commits: list[dict]) -> None:
    with replaying():  # the batch file holds them durably
        for commit in commits:
            atomic_write_json(repo_root / ".av" / "commits" / f"{commit['hash']}.json", commit)


def _flush_imported(repo_root: Path, pieces: Path, batch: list) -> None:
    """One new batch file, one fsync, then the commit files."""
    from av_engine.integrity import commit_state

    new = [c for c in batch if commit_state(repo_root / ".av" / "commits" / f"{c['hash']}.json")[0] != "ok"]
    batch.clear()
    if not new:
        return
    number = max((int(p.stem) for p in pieces.glob("*.jsonl")), default=-1) + 1
    with open(pieces / f"{number:08d}.jsonl", "wb") as handle:
        handle.write(b"".join(json.dumps(c, separators=(",", ":")).encode() + b"\n" for c in new))
        handle.flush()
        os.fsync(handle.fileno())
    _write_imported(repo_root, new)


def _restore_imported(repo_root: Path, pieces: Path) -> None:
    """Rewrites commit files that a crash left missing or torn."""
    from av_engine.integrity import commit_state

    for piece in sorted(pieces.glob("*.jsonl")):
        _write_imported(repo_root, [c for c in _read_piece(piece)
                                    if commit_state(repo_root / ".av" / "commits" / f"{c['hash']}.json")[0] != "ok"])


def _settle_imported(repo_root: Path, folder: Path) -> None:
    """Makes the commit files durable and replaces the batch files by the list of what was added."""
    added = imported_commits(repo_root, folder.name)
    for commit_hash in added:
        with contextlib.suppress(FileNotFoundError), open(repo_root / ".av" / "commits" / f"{commit_hash}.json", "r+b") as handle:
            os.fsync(handle.fileno())
    atomic_write_text(folder / "created.txt", "".join(f"{h}\n" for h in added))
    for piece in (folder / "history").glob("*.jsonl"):
        piece.unlink()

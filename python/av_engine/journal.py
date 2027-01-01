"""The commit journal (`.av/journal`): a commit becomes durable with one fsync.

`_finalize_commit` appends one record (length, sha256, JSON) and fsyncs it; the commit file, ref, queue entry and
index are then written without fsync. Invariant: anything else that moves a ref or rewrites the queue calls
`checkpoint()` first, which fsyncs what the records describe and empties the journal. So a journal that still holds
records means refs and queue haven't changed since those commits, and replaying them is safe. The index may move on
(`add` doesn't checkpoint): replaying only clears flags that are stale."""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from pathlib import Path

from av_engine import fsutil

NAME = "journal"
#: Records after which a commit checkpoints by itself, to bound the file and the work of a replay.
MAX_RECORDS = 16
_HEADER = struct.Struct("<I32s")
_verified: dict[str, tuple[int, int]] = {}  # journal -> (size, mtime_ns) already replayed by this process


def path(repo_root: Path) -> Path:
    return repo_root / ".av" / NAME


def pending(repo_root: Path) -> bool:
    try:
        return os.stat(path(repo_root)).st_size > 0
    except OSError:
        return False


def append(repo_root: Path, record: dict) -> None:
    """Writes one record and fsyncs: the durability point of a commit. The caller holds the repository lock."""
    body = json.dumps(record, separators=(",", ":")).encode()
    with open(path(repo_root), "ab") as handle:
        handle.write(_HEADER.pack(len(body), hashlib.sha256(body).digest()) + body)
        handle.flush()
        os.fsync(handle.fileno())


_HASH = re.compile(r"[0-9a-f]{64}")


def _sound(record) -> bool:
    """A repository may come from someone else: only a record that names a commit id and a branch ref is replayed."""
    from av_core.relpath import rel_path_problem

    try:
        commit, ref, old = record["commit"], record["ref"], record["old"]
        return bool(_HASH.fullmatch(commit["hash"]) and isinstance(commit["tree"], dict)
                    and (old == "" or _HASH.fullmatch(old))
                    and (ref is None or (ref.startswith("refs/heads/") and rel_path_problem(ref) is None))
                    and all(isinstance(entry["remote"], str) for entry in record["queue"]))
    except (KeyError, TypeError, AttributeError):
        return False


def read(repo_root: Path) -> list[dict]:
    """Every complete record. A torn, damaged or malformed one (and what follows it) is ignored."""
    try:
        data = path(repo_root).read_bytes()
    except OSError:
        return []
    records, offset = [], 0
    while offset + _HEADER.size <= len(data):
        length, digest = _HEADER.unpack_from(data, offset)
        body = data[offset + _HEADER.size:offset + _HEADER.size + length]
        if len(body) != length or hashlib.sha256(body).digest() != digest:
            break
        try:
            record = json.loads(body)
        except ValueError:
            break
        if not _sound(record):
            break
        records.append(record)
        offset += _HEADER.size + length
    return records


def _read_json(file: Path):
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def recover(repo_root: Path) -> int:
    """Re-applies whatever a crash lost of the journalled commits. Idempotent; returns the number of records."""
    from av_engine.pending import queue_pending_push
    from av_engine.refs import append_reflog

    if not pending(repo_root):
        return 0
    with fsutil.RepoLock(repo_root), fsutil.replaying():
        records = read(repo_root)
        if records and "pending" in records[-1]:
            _recover_queue(repo_root, records[-1]["pending"])
        for record in records:
            commit = record["commit"]
            target = repo_root / ".av" / "commits" / f"{commit['hash']}.json"
            if (_read_json(target) or {}).get("hash") != commit["hash"]:
                fsutil.atomic_write_json(target, commit)
            for entry in record["queue"]:
                queue_pending_push(repo_root, commit["hash"], entry["ref_name"], remote=entry["remote"])
            ref = record["ref"]
            ref_file = repo_root / ".av" / (ref or "HEAD")
            current = ref_file.read_text(encoding="utf-8").strip() if ref_file.is_file() else ""
            if current in (record["old"], "") and current != commit["hash"]:
                fsutil.atomic_write_text(ref_file, commit["hash"])
                append_reflog(repo_root, ref or "HEAD", record["old"] or None, commit["hash"], "recovered commit")
        checked_out = _checked_out(repo_root)
        # the index describes what is checked out: a commit made on another branch says nothing about it
        mine = [r for r in records if r["ref"] == checked_out]
        if mine:
            _recover_index(repo_root, mine[-1]["commit"]["tree"])
    return len(records)


def _checked_out(repo_root: Path) -> str | None:
    """The branch ref HEAD names, or None when it names a commit."""
    try:
        head = (repo_root / ".av" / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return head[len("ref: "):] if head.startswith("ref: ") else None


def recover_on_open(repo_root: Path) -> None:
    """`recover` for command start-up, skipped while this process has already replayed this exact journal."""
    try:
        found = os.stat(path(repo_root))
    except OSError:
        return
    stamp = (found.st_size, found.st_mtime_ns)
    if found.st_size and _verified.get(str(repo_root)) != stamp:
        recover(repo_root)
        _verified[str(repo_root)] = stamp


def _recover_queue(repo_root: Path, snapshot: list[dict]) -> None:
    from av_engine.pending import load_pending_push, save_pending_push
    from av_engine.exceptions import CorruptStateError

    try:
        present = load_pending_push(repo_root)
    except CorruptStateError:
        present = []
    if not present and snapshot:
        save_pending_push(repo_root, snapshot)
    elif not present:
        (repo_root / ".av" / "pending_push").unlink(missing_ok=True)


def _recover_index(repo_root: Path, tree: dict) -> None:
    from av_engine.exceptions import CorruptStateError
    from av_engine.index import Index

    try:
        idx = Index(repo_root)
    except CorruptStateError:
        # A power cut leaves it empty or zero-filled; any other damage is kept for the user to see.
        if (repo_root / ".av" / "index").read_bytes().strip(b"\0"):
            return
        idx = None
    if idx is None or (not idx.entries and not idx.removed and tree):
        # Lost with the crash: rebuilt from the commit. mtime_ns 0 makes status re-check every file.
        fsutil.atomic_write_json_compact(repo_root / ".av" / "index", {"entries": {
            rel: {"hash": info["hash"], "size": info.get("size", 0), "mtime_ns": 0,
                  "type": info.get("type", "artifact"), "staged": False,
                  "pointer": rel + ".av-pointer" if info.get("type") == "artifact" else None,
                  **{k: info[k] for k in ("layers", "chunks", "blocks") if info.get(k)}}
            for rel, info in tree.items()}})
        return
    stale = [e for rel, e in idx.entries.items() if e.get("staged") and tree.get(rel, {}).get("hash") == e.get("hash")]
    removed = [rel for rel in idx.removed if rel not in tree]
    if stale or removed:
        for entry in stale:
            entry["staged"] = False
        idx.removed = [rel for rel in idx.removed if rel in tree]
        idx.save()


def _sync(file: Path) -> None:
    try:
        with open(file, "r+b") as handle:
            os.fsync(handle.fileno())
    except FileNotFoundError:
        pass


def checkpoint(repo_root: Path) -> None:
    """Makes the journalled commits durable in their own files and empties the journal."""
    if fsutil.applying() or not pending(repo_root):
        return
    with fsutil.RepoLock(repo_root):
        recover(repo_root)
        av = repo_root / ".av"
        files = {av / "index", av / "pending_push"}
        for record in read(repo_root):
            files.add(av / "commits" / f"{record['commit']['hash']}.json")
            files.add(av / (record["ref"] or "HEAD"))
        for file in files:
            _sync(file)
        with open(path(repo_root), "wb") as handle:
            os.fsync(handle.fileno())

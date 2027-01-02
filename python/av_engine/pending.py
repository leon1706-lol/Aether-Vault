"""The offline queue: what still has to reach the registry, and sending it."""
from __future__ import annotations

from typing import TYPE_CHECKING
import json
from pathlib import Path

from av_engine import journal
from .envsnapshot import canonical_env_bytes, env_snapshot_file, env_snapshot_id
from .exceptions import CorruptStateError
from .fsutil import RepoLock, applying, atomic_write_json_compact, atomic_write_text, read_text_with_retry
from .repo import ORIGIN

if TYPE_CHECKING:
    from av_engine.client import VaultClient


def load_pending_push(repo_root: Path) -> list[dict]:
    """Load the queue of commits not yet pushed to the remote server."""
    path = repo_root / ".av" / "pending_push"
    if not path.exists():
        return []
    try:
        pending = json.loads(read_text_with_retry(path))
        if not isinstance(pending, list):
            raise ValueError("expected a list")
    except (OSError, ValueError) as exc:
        # Never read as empty: the next save would discard every queued commit for good.
        raise CorruptStateError(f"{path} can't be read ({exc}); left as it is.") from exc
    return pending


def save_pending_push(repo_root: Path, pending: list[dict]) -> None:
    """Persist the pending-push queue, removing the file once it's empty."""
    path = repo_root / ".av" / "pending_push"
    if not pending:
        path.unlink(missing_ok=True)
        return
    atomic_write_json_compact(path, pending)


def _entry_remote(entry: dict) -> str:
    return entry.get("remote") or ORIGIN


def queue_pending_push(repo_root: Path, commit_hash: str, ref_name: str | None, remote: str = ORIGIN) -> None:
    """Append a commit/ref pair to the pending-push queue, once per (commit, remote):
    `_finalize_commit` queues ahead of the ref move and its failure paths may queue again.
    An entry for the default remote carries no `remote` key, so old queues read unchanged."""
    queue_pending_pushes(repo_root, [(commit_hash, ref_name)], remote)


def queue_pending_pushes(repo_root: Path, pairs: list[tuple[str, str | None]], remote: str = ORIGIN) -> None:
    """`queue_pending_push` for many `(commit, ref)` pairs in one write of the queue."""
    def missing(entries: list[dict]) -> list[tuple[str, str | None]]:
        have = {e.get("commit_hash") for e in entries if _entry_remote(e) == remote}
        wanted: dict[str, str | None] = {}
        for commit_hash, ref_name in pairs:
            if commit_hash not in have:
                wanted.setdefault(commit_hash, ref_name)
        return list(wanted.items())

    if not applying() and journal.pending(repo_root):
        if not missing(load_pending_push(repo_root)):
            return
        # Before the queue lock: the commit writer takes the repository lock first, then this one.
        journal.checkpoint(repo_root)
    with RepoLock(repo_root, "queue.lock"):
        pending = load_pending_push(repo_root)
        new = missing(pending)
        for commit_hash, ref_name in new:
            entry = {"commit_hash": commit_hash, "ref_name": ref_name}
            if remote != ORIGIN:
                entry["remote"] = remote
            pending.append(entry)
        if new:
            save_pending_push(repo_root, pending)


def remove_pending_push(repo_root: Path, commit_hashes: set[str], remote: str = ORIGIN) -> list[dict]:
    """Drops delivered commits of `remote` from whatever the queue holds now, so an entry
    another process (or another remote) queued meanwhile survives. Returns what is left
    for every remote."""
    journal.checkpoint(repo_root)
    with RepoLock(repo_root, "queue.lock"):
        remaining = [entry for entry in load_pending_push(repo_root)
                     if not (entry.get("commit_hash") in commit_hashes and _entry_remote(entry) == remote)]
        save_pending_push(repo_root, remaining)
    return remaining


def upload_commit_objects(
    repo_root: Path, client: "VaultClient", tree: dict, only_paths: set[str] | None = None
) -> bool:
    """Upload every tracked file's object/layer shards referenced by a commit tree,
    covering `code` and `artifact` alike (a remote checkout needs code's bytes too).

    MUST run BEFORE push_commit(): the server accepts a commit's tree unconditionally
    (its object_hash column is deliberately not a real FK), so this function's return
    value is the ONLY signal that an object genuinely failed to land. Returns True only
    when every upload succeeded; callers MUST queue rather than call push_commit() on
    False -- never land commit metadata referencing bytes that were never stored.

    `only_paths`, when given, scopes the scan to just those tree entries -- O(files
    changed in this commit) instead of O(every tracked file), since an unchanged file's
    object was already confirmed present server-side when IT was committed. V1.5.0:
    `commit_staged`'s live path passes the staged set here; the offline-queue RETRY path
    (`flush_pending_push`, below) deliberately does NOT -- a queued commit is exactly the
    "something already went wrong" case where re-scanning that commit's full historical
    tree as a self-healing pass is worth the extra cost.

    Uploads are batch-checked then sent in parallel (small thread pool). When
    `.av/env_snapshot.json` exists it is uploaded through this same object flow.
    """
    from av_engine import blocklist

    candidates: dict[str, Path] = {}  # hash -> object file on disk, dedup'd
    scan_items = tree.items() if only_paths is None else (
        (rel_path, info) for rel_path, info in tree.items() if rel_path in only_paths
    )
    for _rel_path, info in scan_items:
        parts = list(info.get("layers", [])) + list(info.get("chunks", []))
        for part in parts:
            p_hash = part["hash"]
            p_obj = repo_root / ".av" / "objects" / p_hash[:2] / p_hash[2:]
            if p_obj.exists():
                candidates.setdefault(p_hash, p_obj)
        for list_digest in blocklist.entry_digests(info):  # checksum lists ride along; a registry without them just ignores them
            list_obj = repo_root / ".av" / "objects" / list_digest[:2] / list_digest[2:]
            if list_obj.exists():
                candidates.setdefault(list_digest, list_obj)
        # Layer-split safetensors and CDC-chunked checkpoints deliberately never upload a
        # whole-file blob (the shards carry all the bytes); only unsplit files do.
        if not parts:
            obj_file = repo_root / ".av" / "objects" / info["hash"][:2] / info["hash"][2:]
            if obj_file.exists():
                candidates.setdefault(info["hash"], obj_file)

    env_file = env_snapshot_file(repo_root)
    if env_file.exists():
        try:
            snap = json.loads(env_file.read_text(encoding="utf-8"))
            sid = env_snapshot_id(snap)
            # The CAS object must contain EXACTLY the canonical bytes the id hashes --
            # uploading the pretty-printed .av/env_snapshot.json instead makes the server
            # reject it (sha256 mismatch -> 400).
            obj_path = repo_root / ".av" / "objects" / sid[:2] / sid[2:]
            if not obj_path.exists():
                obj_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(obj_path,
                                  canonical_env_bytes(snap).decode("utf-8"))
                # atomic_write_text adds nothing; but keep bytes exact:
                obj_path.write_bytes(canonical_env_bytes(snap))
            candidates.setdefault(sid, obj_path)
        except (OSError, ValueError):
            pass  # a corrupt snapshot never blocks a push

    if not candidates:
        return True

    found = client.batch_check_objects(list(candidates.keys()))
    missing = {h: p for h, p in candidates.items() if h not in found}
    if not missing:
        return True

    # V1.6.0 (WS2.1): imported locally -- only a real commit/push with actual missing
    # objects reaches this line; core.py's own module scope is paid by every status/add.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(missing))) as pool:
        futures = [
            pool.submit(client.upload_object, path, h, known_missing=True)
            for h, path in missing.items()
        ]
        # `.result()` for every future first (not a short-circuiting `all()` over the
        # generator) -- an exception from a LATER future must still surface.
        results = [future.result() for future in futures]
        return all(results)


def _ref_contains(repo_root: Path, ref_hash: str | None, commit_hash: str) -> bool:
    """Is `commit_hash` `ref_hash` or one of its ancestors, by this repo's own commit files? A commit this repo doesn't hold reads as not containing it."""
    stack, seen = [ref_hash] if ref_hash else [], set()
    while stack:
        current = stack.pop()
        if current == commit_hash:
            return True
        if current in seen:
            continue
        seen.add(current)
        commit_path = repo_root / ".av" / "commits" / f"{current}.json"
        if commit_path.exists():
            stack.extend(json.loads(read_text_with_retry(commit_path)).get("parents") or [])
    return False


def flush_pending_push(repo_root: Path, client: "VaultClient", skip: set[str] | None = None,
                       remote: str = ORIGIN) -> list[dict]:
    """Retry pushing queued commits to the remote server. Returns the entries still
    pending. `server_available()` only proves the server is up, not that this client's
    token is valid -- a bad token surfaces as AuthenticationError, caught here and treated
    like "server unreachable" (queue and retry later), stopping the rest of the queue
    since the same bad token would fail identically for every remaining entry. `skip` holds
    commits a caller is about to push itself."""
    pending = [entry for entry in load_pending_push(repo_root)
               if entry.get("commit_hash") not in (skip or set()) and _entry_remote(entry) == remote]
    if not pending or not client.server_available():
        return load_pending_push(repo_root)

    from av_engine.client import AuthenticationError, RefRaceError

    delivered: set[str] = set()
    for entry in pending:
        commit_path = repo_root / ".av" / "commits" / f"{entry['commit_hash']}.json"
        if not commit_path.exists():
            delivered.add(entry["commit_hash"])
            continue
        with open(commit_path, "r") as f:
            commit_data = json.load(f)
        try:
            # A False return means an object genuinely failed to upload again -- skip
            # push_commit() and fall through to still_pending.append(entry) below.
            if upload_commit_objects(repo_root, client, commit_data.get("tree", {})) \
                    and client.push_commit(commit_data):
                ref_ok = True
                if entry.get("ref_name"):
                    _parents = commit_data.get("parents") or []
                    try:
                        ref_ok = client.update_ref(
                            entry["ref_name"], entry["commit_hash"],
                            expected_hash=_parents[0] if _parents else None,
                        )
                    except RefRaceError as race:
                        # The server took this commit before dying and the answer never came: the swap loses to its own earlier
                        # write, and retrying can't ever win. Otherwise it's a real race -- keep it queued and keep draining the
                        # rest, since unlike AuthenticationError this isn't systemic.
                        ref_ok = _ref_contains(repo_root, race.current, entry["commit_hash"])
                if ref_ok:
                    delivered.add(entry["commit_hash"])
        except AuthenticationError:
            remove_pending_push(repo_root, delivered, remote)  # everything not yet attempted stays queued
            raise

    return remove_pending_push(repo_root, delivered, remote)

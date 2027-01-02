"""Objects in the store: writing them atomically and materialising files from them."""
from __future__ import annotations

from typing import TYPE_CHECKING
import hashlib
import os
from pathlib import Path

import click

from av_core.outputmode import current_output_mode
from av_engine.pathsafe import ensure_parent_dirs, safe_repo_path
from .exceptions import MissingObjectError
from .repo import resolve_remote
from .threads import _get_aether_core

if TYPE_CHECKING:
    from av_engine.client import VaultClient


def _assemble_natively(repo_root: Path, target_root: Path, rel_path: str, file_hash: str, pieces: list) -> bool:
    """The C++ core's verified, atomic write (shared with the native launcher). False when it cannot do this one
    (no extension, a missing, compressed or damaged object): the Python body then repairs or reports it."""
    core = _get_aether_core()
    if core is None or not hasattr(core, "assemble_file"):
        return False
    parts = [(digest, -1 if piece.get("size") is None else piece["size"],
              -1 if piece.get("offset") is None else piece["offset"]) for digest, piece in pieces]
    try:
        core.assemble_file(str(repo_root / ".av" / "objects"), str(target_root), rel_path, file_hash, parts)
    except (RuntimeError, OSError, TypeError, ValueError):
        return False
    return True


def materialize_file(
    repo_root: Path,
    client: "VaultClient",
    rel_path: str,
    h: str,
    layers: list | None = None,
    chunks: list | None = None,
    *,
    verify: bool = False,
    target_root: Path | None = None,
    quiet: bool = False,
) -> None:
    """Writes a tracked path's content to the working tree from the CAS -- whole-object,
    reassembled from safetensors layers, or reassembled from CDC chunks, downloading
    missing pieces from the remote. Shared by `checkout`, `av stash pop`/`apply`,
    clone/pull, and merge, so all of them restore a file identically.

    V1.6.0 (Probleme.md): layered/chunked entries reassemble straight into the working
    tree and stop there -- they no longer also `shutil.copy2` the reassembled bytes into
    `.av/objects/<whole-hash>`. That extra write duplicated the whole artifact on disk
    (shards *and* a full second copy) on every restore, undoing the storage saving
    `add()` deliberately avoids for split artifacts (Probleme #47) and roughly doubling
    the I/O for a large checkpoint's checkout. The trade-off: a repeat checkout of the
    same layered/chunked entry (e.g. `checkout` back onto the same commit) now always
    re-reassembles from shards rather than short-circuiting off a cached whole blob --
    correct either way, just not free the second time. No consumer relies on that whole
    blob existing for a split entry: `push_objects`/`upload_commit_objects` already skip
    it (it was never uploaded), and `doctor`'s orphan/missing checks are shard-aware.

    V1.8.0: `target_root` redirects the write to `<target_root>/<rel_path>` (the object store
    stays `repo_root`'s), so `av inspect REF:path` / `av diff --content` read a committed file
    through this same reassembly instead of a second one. `quiet` drops the progress lines."""
    layers = layers or []
    chunks = chunks or []
    dest = ensure_parent_dirs(target_root or repo_root, rel_path)
    objects = repo_root / ".av" / "objects"

    def local(digest: str) -> Path:
        return objects / digest[:2] / digest[2:]

    def announce(text: str) -> None:
        if not quiet and current_output_mode() != "json":  # progress line; never inside a JSON envelope
            click.echo(text)

    def piece_path(digest: str, kind: str) -> Path:
        path = local(digest)
        if not path.exists() and client.server_available():
            client.download_object(digest, path)
        if not path.exists():
            raise click.ClickException(f"Missing {kind} {digest} for {rel_path}; aborted to avoid a corrupt artifact")
        return path

    if layers:
        announce(f"Reassembling {rel_path} from {len(layers)} layers...")
        pieces, kind = [(p["hash"], p) for p in layers], "layer"
    elif chunks:
        ordered = sorted(chunks, key=lambda c: c.get("offset", 0))
        announce(f"Reassembling {rel_path} from {len(ordered)} chunks...")
        pieces, kind = [(p["hash"], p) for p in ordered], "chunk"
    else:
        path = local(h)
        if not path.exists():
            if not client.server_available():
                raise MissingObjectError(f"Object {h} for {rel_path} is missing; {rel_path} was not restored.")
            announce(f"Downloading {rel_path}...")
            if not client.download_object(h, dest):  # verified and moved into place by the client
                raise MissingObjectError(f"Object {h} for {rel_path} is missing; {rel_path} was not restored.")
            path.parent.mkdir(parents=True, exist_ok=True)
            _copy_verified(dest, path, h)
            return
        pieces, kind = [(h, {})], "object"

    if _assemble_natively(repo_root, target_root or repo_root, rel_path, h, [] if kind == "object" else pieces):
        return

    import secrets

    tmp = dest.with_name(f".av-restore-{secrets.token_hex(6)}")
    whole = hashlib.sha256()
    try:
        with open(tmp, "xb") as f_out:
            for digest, piece in pieces:
                for attempt in (0, 1):
                    start, snapshot = f_out.tell(), whole.copy()
                    path = piece_path(digest, kind) if kind != "object" else local(digest)
                    got = _stream_piece(f_out, path, whole)
                    if got == digest and piece.get("size") in (None, f_out.tell() - start) and piece.get("offset") in (None, start):
                        break
                    f_out.seek(start)
                    f_out.truncate()
                    whole = snapshot
                    # A damaged local copy is replaced when a fresh one can be fetched, never reused.
                    if attempt or not client.server_available() or not (path.unlink(missing_ok=True) or client.download_object(digest, path)):
                        what = f"Object {digest} for {rel_path} is corrupt; {rel_path} was not touched." \
                            if kind == "object" else f"The {kind} {digest} of {rel_path} is corrupt; {rel_path} was not touched."
                        raise MissingObjectError(what)
            if whole.hexdigest() != h:
                raise MissingObjectError(f"Reassembled {rel_path} does not match its hash {h}.")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _stream_piece(f_out, src: Path, whole) -> str:
    """Copies the raw bytes of the object file `src` (decoded when it is stored compressed) into `f_out`, feeding
    `whole` too; returns the piece's sha256."""
    from av_engine import objstore

    piece = hashlib.sha256()
    try:
        for buf in objstore.iter_object(src):
            piece.update(buf)
            whole.update(buf)
            f_out.write(buf)
    except ValueError:  # a damaged compressed object reads as corrupt, which the caller replaces or reports
        return "damaged"
    return piece.hexdigest()


def _copy_verified(src: Path, dst: Path, digest: str) -> None:
    """Puts a copy of `src` at `dst` only if its bytes hash to `digest` (the cached object of a fresh download)."""
    import secrets

    tmp = dst.with_name(f".av-restore-{secrets.token_hex(6)}")
    try:
        with open(tmp, "xb") as f_out:
            if _stream_piece(f_out, src, hashlib.sha256()) != digest:
                raise MissingObjectError(f"Object {digest} was damaged in transit.")
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def read_committed_to_temp(repo_root: Path, rel_path: str, entry: dict, temp_root: Path) -> Path:
    """One committed file, reassembled by `materialize_file` into `temp_root/<rel_path>` (never
    the working tree). A registry client is built only when a piece is missing locally."""
    client = None
    if tree_missing_objects(repo_root, {rel_path: entry}):
        from av_engine.client import VaultClient

        client = VaultClient(*resolve_remote(repo_root))
    materialize_file(repo_root, client, rel_path, entry["hash"], entry.get("layers"), entry.get("chunks"),
                     target_root=temp_root, quiet=True)
    return temp_root / rel_path


def _object_digest(path: Path) -> str:
    """sha256 of an object file's raw bytes; "damaged" when a compressed object cannot be decoded."""
    from av_engine import objstore

    try:
        return objstore.hash_object(path)
    except ValueError:
        return "damaged"


def tree_missing_objects(repo_root: Path, tree: dict, *, verify: bool = False) -> list[str]:
    """Paths of a flat tree whose bytes aren't all in the local object store, checked before
    anything is written so a failure leaves the working tree as it was. `verify` also hashes
    whole-file objects. A split entry's shards are verified when it is reassembled."""
    objects = repo_root / ".av" / "objects"

    def local(digest: str) -> Path:
        return objects / digest[:2] / digest[2:]

    missing = []
    for rel_path, info in tree.items():
        parts = [item["hash"] for item in (info.get("layers") or info.get("chunks") or [])]
        if parts:
            if not all(local(digest).exists() for digest in parts):
                missing.append(rel_path)
            continue
        path = local(info["hash"])
        if not path.exists() or (verify and _object_digest(path) != info["hash"]):
            missing.append(rel_path)
    return missing


def remove_file_and_pointer(repo_root: Path, rel_path: str) -> None:
    """Deletes a working-tree file (and its `.av-pointer` sibling, if any), pruning now-empty
    parent directories — extracted from `checkout()`'s "this path no longer exists in the
    target commit" cleanup so `av stash push`/`av unstage` can remove a file the same way.
    """
    file_path = safe_repo_path(repo_root, rel_path, follow_final=True)
    if file_path.exists() and file_path.is_file():
        file_path.unlink()
        try:
            for parent in file_path.parents:
                if parent == repo_root or parent.name == ".av":
                    break
                if not any(parent.iterdir()):
                    parent.rmdir()
                else:
                    break
        except Exception:
            pass
    ptr_path = safe_repo_path(repo_root, rel_path + ".av-pointer", follow_final=True)
    if ptr_path.exists() and ptr_path.is_file():
        ptr_path.unlink()


def _replace_or_accept_concurrent_publish(src: Path, dest: Path) -> None:
    """`os.replace(src, dest)`, tolerant of another thread/process concurrently publishing
    the SAME content-addressed object under `dest`. On POSIX, renaming onto an existing
    destination is atomic and the loser's rename simply overwrites with byte-identical
    content -- harmless. On WINDOWS, the underlying `MoveFileExW` call can instead raise
    `PermissionError` ([WinError 5], ERROR_ACCESS_DENIED) when two renames race the exact
    same destination path, even though `dest` ends up with correct content either way --
    a real bug, found live via `av benchmark`'s parallel staging of duplicate-content
    fixture files (two synthetic files with identical bytes hash to the same object, and
    two staging workers raced to publish it; Probleme.md #185). Only re-raises when `dest`
    genuinely never appeared -- a real, unrelated I/O failure."""
    try:
        os.replace(src, dest)
    except OSError:
        if dest.exists():
            src.unlink(missing_ok=True)
        else:
            raise


def _atomic_publish_object(obj_path: Path, write_fn) -> None:
    """Publishes a CAS object at `obj_path` by writing to a temp file in the same shard
    directory first, then `os.replace` -- never write straight to the final content-
    addressed name. `write_fn(tmp_path)` does the actual write (a plain copy, or a streamed
    reassembly from a source offset).

    V1.5.0: this closes a race that existed even before threading -- two files with
    identical content (a common case for ML checkpoints: an unchanged encoder re-saved
    alongside a changed head) hash to the same `obj_path`, and a `Ctrl-C` mid-`shutil.copy2`
    could already leave a torn object under that name for a single-threaded `av add`.
    Parallel staging (see av_areas/vault/service/staging.py) makes the *concurrent*-write version of this race
    real too: two worker threads racing the exact same destination name.
    """
    if obj_path.exists():
        return
    import uuid  # V1.6.0 (WS2.1): only reached for a genuinely new/changed object -- never
                  # worth core.py's own module scope, which every status/add pays for.
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = obj_path.with_name(f"{obj_path.name}.tmp.{uuid.uuid4().hex[:8]}")
    try:
        write_fn(tmp)
        # Another thread may have published the same content-addressed object while this
        # one was writing its own temp copy -- that's fine content-wise (the loser's temp
        # file is byte-identical), but os.replace() is only guaranteed atomic-and-silent
        # about it on POSIX; see _replace_or_accept_concurrent_publish for why Windows
        # needs the extra check.
        _replace_or_accept_concurrent_publish(tmp, obj_path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:  # pragma: no cover - temp file vanished or locked between exists() and unlink()
                pass

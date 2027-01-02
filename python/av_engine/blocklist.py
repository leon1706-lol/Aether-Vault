"""Checksum lists for large objects.

A layer or whole file over `MIN_SIZE` gets a small JSON object in the CAS holding the SHA-256 of each 1 MiB block. The entry
that owns the data names it with one extra key, `blocks`, so the commit hash covers it. With the list, a reader can fetch
and verify a byte range by its blocks instead of the whole object. The list is a hint that proves "these blocks are what the
committer recorded": a missing, damaged or unmatching list is never an error, readers fall back to whole pieces.

The list is canonical JSON, so the same file gives the same list on every platform."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

BLOCK = 1 << 20
MIN_SIZE = 16 << 20
KEY = "blocks"
VERSION = 1
_HEX = set("0123456789abcdef")
ARCHIVES = (".zip", ".tar")
MEMBERS = 100_000
TENSORS = 100_000
FIRST_HEADER, MAX_HEADER = 1 << 20, 256 << 20  # GGUF: vocabularies make headers large


# On: the block hashes come from the reads staging makes anyway, and `av add` takes at most a few percent longer
# (development/BENCHMARKS-driver.md).
DEFAULT_ON = True


def enabled(repository: str | None = None) -> bool:
    """Whether new commits get lists: `AV_BLOCKLISTS` if set, else the repository's `blocklists` setting, else the default."""
    setting = os.environ.get("AV_BLOCKLISTS", "").strip().lower() or (repository or "").strip().lower()
    return setting in ("1", "on", "true", "yes") if setting else DEFAULT_ON


def wanted(size: int, repository: str | None = None) -> bool:
    return size > MIN_SIZE and enabled(repository)


def canonical(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def build(object_id: str, size: int, hashes: list[str], extra: dict[str, Any] | None = None) -> tuple[str, bytes]:
    """(digest, bytes) of the list object for `object_id`, an object of `size` bytes whose block hashes are `hashes`."""
    doc: dict[str, Any] = {"av_blocks": VERSION, "block": BLOCK, "object": object_id, "sha256": hashes, "size": size}
    if extra:
        doc.update(extra)
    data = canonical(doc)
    return hashlib.sha256(data).hexdigest(), data


def hash_region(path: Path, offset: int, length: int, block: int = BLOCK) -> list[str]:
    """SHA-256 of every `block` of [offset, offset + length) of a file, in order. Parallel in the native module."""
    try:
        import aether_core

        native = getattr(aether_core, "hash_blocks", None)
    except ImportError:  # pragma: no cover - the extension is always built here; the fallback is for source-only installs
        native = None
    if native is not None:
        return list(native(str(path), offset, length, block))
    out: list[str] = []  # pragma: no cover - same
    with open(path, "rb") as handle:  # pragma: no cover - same
        handle.seek(offset)
        left = length
        while left > 0:
            data = handle.read(min(block, left))
            if not data:
                break
            out.append(hashlib.sha256(data).hexdigest())
            left -= len(data)
    return out  # pragma: no cover - same


def is_archive(path: str | Path) -> bool:
    return str(path).lower().endswith(ARCHIVES)


def archive_index(path: Path) -> list[list[Any]] | None:
    """[name, offset, stored size, real size, method, CRC or None] of every file in a .zip or plain .tar, so that a reader can
    show it as a folder without scanning it. `offset` is a zip member's local header, or a tar member's data. None when the
    archive is one a reader has to look at itself: unreadable, encrypted, sparse, unusual compression or too many members."""
    import tarfile
    import zipfile

    found: list[list[Any]] = []
    try:
        if str(path).lower().endswith(".zip"):
            with zipfile.ZipFile(path) as opened:
                for info in opened.infolist():
                    if info.is_dir():
                        continue
                    # a backslash is rewritten on Windows only, which would give another list on another system
                    if info.flag_bits & 1 or "\\" in info.orig_filename or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                        return None
                    found.append([info.filename, info.header_offset, info.compress_size, info.file_size, info.compress_type, info.CRC])
        else:
            with tarfile.open(path, mode="r:") as opened:
                for member in opened:
                    if not member.isreg():
                        continue
                    if member.sparse is not None or len(found) >= MEMBERS:
                        return None
                    name = "/".join(part for part in member.name.split("/") if part != ".")
                    found.append([name, member.offset_data, member.size, member.size, zipfile.ZIP_STORED, None])
    except Exception:  # an index is only a hint: whatever the file is, committing it must work
        return None
    return found if len(found) <= MEMBERS else None


def gguf_index(path: Path) -> list[Any] | None:
    """[data start, [[name, type id, shape, offset in the file]]] of a .gguf file, so that a reader finds a tensor without
    parsing the header (which carries the vocabulary too). None when the header is not one a reader could trust."""
    from av_engine import gguf_header

    length = FIRST_HEADER
    try:
        with open(path, "rb") as handle:
            header = handle.read(length)
            while True:
                try:
                    end, alignment, found = gguf_header.layout(header)
                    break
                except ValueError:
                    more = handle.read(length) if length < MAX_HEADER else b""
                    if not more:
                        return None
                    header, length = header + more, length * 2
    except OSError:
        return None
    if alignment <= 0 or alignment & (alignment - 1) or len(found) > TENSORS:
        return None
    start = (end + alignment - 1) // alignment * alignment
    return [start, [[name, kind, shape, start + offset] for name, kind, shape, offset in found]]


def parse(data: bytes, object_id: str | None = None, size: int | None = None) -> dict[str, Any] | None:
    """The list document when `data` is a well-formed list (and, if given, for that object and size), else None. The caller
    has already checked that `data` hashes to the digest the entry names."""
    try:
        doc = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("av_blocks") != VERSION:
        return None
    block, total, hashes = doc.get("block"), doc.get("size"), doc.get("sha256")
    if not (isinstance(block, int) and not isinstance(block, bool) and 1 <= block <= 1 << 30 and block & (block - 1) == 0):
        return None
    if not (isinstance(total, int) and not isinstance(total, bool) and total >= 0) or not isinstance(hashes, list):
        return None
    if len(hashes) != -(-total // block) or not all(isinstance(h, str) and len(h) == 64 and set(h) <= _HEX for h in hashes):
        return None
    if (object_id is not None and doc.get("object") != object_id) or (size is not None and total != size):
        return None
    if canonical(doc) != data:
        return None
    return doc


def entry_digests(entry: dict[str, Any]) -> list[str]:
    """Every list object an entry names: its own and those of its layers, without duplicates, in order."""
    found: list[str] = []
    for source in [entry, *(entry.get("layers") or [])]:
        digest = source.get(KEY) if isinstance(source, dict) else None
        if isinstance(digest, str) and len(digest) == 64 and digest not in found:
            found.append(digest)
    return found


def _targets(entry: dict[str, Any]):
    """(list digest, object id, size) for the whole file or each layer of an entry that names a list."""
    if isinstance(entry.get(KEY), str):
        yield entry[KEY], entry.get("hash"), entry.get("size")
    for layer in entry.get("layers") or []:
        if isinstance(layer, dict) and isinstance(layer.get(KEY), str):
            yield layer[KEY], layer.get("hash"), layer.get("size")


def _block_hashes(path: Path, block: int) -> list[str]:
    from av_engine import objstore

    out: list[str] = []
    hasher, filled = hashlib.sha256(), 0
    for data in objstore.iter_object(path):
        view = memoryview(data)
        while view:
            take = view[:block - filled]
            hasher.update(take)
            filled += len(take)
            view = view[len(take):]
            if filled == block:
                out.append(hasher.hexdigest())
                hasher, filled = hashlib.sha256(), 0
    if filled:
        out.append(hasher.hexdigest())
    return out


def check_lists(repo_root: Path, trees: list[dict[str, Any]], quick: bool = False) -> dict[str, Any]:
    """What `av fsck` reports about checksum lists. A list is a hint, so none of this makes the repository unsound: a list that is
    missing or does not fit is reported as one that can be rebuilt (`av add` the file again). Unless `quick`, the blocks of
    the stored data are re-hashed and compared with the list."""
    from av_engine import objstore

    seen: set[tuple[str, str]] = set()
    report: dict[str, Any] = {"checked": 0, "missing": [], "invalid": []}
    for tree in trees:
        for rel, entry in tree.items():
            if not isinstance(entry, dict):
                continue
            for digest, object_id, size in _targets(entry):
                if (digest, str(object_id)) in seen:
                    continue
                seen.add((digest, str(object_id)))
                path = objstore.object_file(repo_root, digest)
                if not path.exists():
                    report["missing"].append({"path": rel, "id": digest})
                    continue
                report["checked"] += 1
                try:
                    data = b"".join(objstore.iter_object(path))
                except (OSError, ValueError):
                    data = b""
                doc = parse(data, object_id, size) if hashlib.sha256(data).hexdigest() == digest else None
                if doc is None:
                    report["invalid"].append({"path": rel, "id": digest, "detail": "does not describe this object"})
                    continue
                source = objstore.object_file(repo_root, str(object_id))
                if not quick and source.exists() and source != path and _block_hashes(source, doc["block"]) != doc["sha256"]:
                    report["invalid"].append({"path": rel, "id": digest, "detail": "block hashes differ from the stored data"})
    return report

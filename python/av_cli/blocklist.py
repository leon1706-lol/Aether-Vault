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


# Off until the owner has seen the cost: staging a 256 MiB file is ~10% slower with lists (target: 5%). `AV_BLOCKLISTS=on` enables them.
DEFAULT_ON = False


def wanted(size: int) -> bool:
    if size <= MIN_SIZE:
        return False
    setting = os.environ.get("AV_BLOCKLISTS", "").strip().lower()
    return setting in ("1", "on", "true", "yes") if setting else DEFAULT_ON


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

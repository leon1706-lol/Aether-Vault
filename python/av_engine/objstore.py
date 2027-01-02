"""Local object store helpers: reading file objects as raw bytes whatever their on-disk form, and compressing them.

A file object lives at `.av/objects/<hh>/<rest>` either as its raw bytes or as an `avz1` object (see
`av_core.codec`); its id is always the sha256 of the raw bytes. Existence checks need no change; anything that
reads content goes through `iter_object` / `hash_object` here. Compression happens once, when a commit records the
object, and never touches the C++ staging path.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from typing import Iterable, Iterator

from av_core import codec as objcodec


def object_file(repo_root: Path, digest: str) -> Path:
    return repo_root / ".av" / "objects" / digest[:2] / digest[2:]


def compression_enabled(repo_root: Path | None = None) -> bool:
    """Off unless asked for: `AV_COMPRESS` (which `--compress/--no-compress` sets), else the repo's `"compress"`
    setting. Only new writes are affected; compressed objects are always readable."""
    env = os.environ.get("AV_COMPRESS", "").strip().lower()
    if env in ("0", "off", "false", "no"):
        return False
    if env:
        return True
    if repo_root is not None:
        from av_engine.repo import load_config

        return repo_compresses(load_config(repo_root))
    return False


def repo_compresses(cfg: dict) -> bool:
    return str(cfg.get("compress", "off")).lower() in ("on", "auto")


def iter_object(path: Path) -> Iterator[bytes]:
    """The raw bytes of the object file at `path`, decoded when it is compressed."""
    return objcodec.iter_object(path)


def hash_object(path: Path) -> str:
    """sha256 of an object's raw bytes (what its id must equal)."""
    digest = hashlib.sha256()
    for block in objcodec.iter_object(path):
        digest.update(block)
    return digest.hexdigest()


def copy_raw(src: Path, dst: Path) -> None:
    """Writes the raw bytes of the object file `src` to `dst`."""
    with open(dst, "wb") as out:
        for block in objcodec.iter_object(src):
            out.write(block)


compress_object = objcodec.compress_file


def raw_size(path: Path) -> int:
    declared = objcodec.decoded_size(path)
    return declared if declared is not None else path.stat().st_size


def decompress_object(path: Path) -> bool:
    """Rewrites a compressed object file as its raw bytes; False when it was not compressed."""
    if not objcodec.is_encoded(path):
        return False
    tmp = path.with_name(path.name + f".tmp.{secrets.token_hex(6)}")
    try:
        with open(tmp, "wb") as dst:
            for i, block in enumerate(objcodec.iter_object(path)):
                if i == 0 and block.startswith(objcodec.MAGIC):
                    return False  # raw bytes that begin with the magic must stay behind their stored header
                dst.write(block)
        os.replace(tmp, path)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def iter_range(path: Path, start: int, end: int | None = None):
    """Raw bytes `start` to `end` of an object file, compressed or not."""
    return objcodec.iter_range(path, start, end)


def _pieces(entry: dict) -> list[str]:
    parts = [p["hash"] for p in (entry.get("layers") or entry.get("chunks") or [])]
    return parts or [entry["hash"]]


def compress_tree_objects(repo_root: Path, tree: dict, only_paths: Iterable[str] | None = None) -> dict:
    """Compresses the objects a commit's tree entries (all of them, or `only_paths`) point at. Never raises."""
    stats = {"compressed": 0, "wrapped": 0, "skipped": 0}
    if not compression_enabled(repo_root):
        return stats
    wanted = None if only_paths is None else set(only_paths)
    seen: set[str] = set()
    for rel, entry in tree.items():
        if wanted is not None and rel not in wanted:
            continue
        for digest in _pieces(entry):
            if digest in seen:
                continue
            seen.add(digest)
            stats[compress_object(object_file(repo_root, digest))] += 1
    return stats


def compress_all(repo_root: Path, *, decompress: bool = False) -> dict:
    """`av gc --compress` / `--decompress`: converts every file object in the store; returns counts and bytes."""
    objects = repo_root / ".av" / "objects"
    stats = {"converted": 0, "skipped": 0, "bytes_before": 0, "bytes_after": 0}
    if not objects.is_dir():
        return stats
    for shard in objects.iterdir():
        if not shard.is_dir() or len(shard.name) != 2:
            continue
        for path in shard.iterdir():
            if ".tmp." in path.name or not path.is_file():
                continue
            before = path.stat().st_size
            done = decompress_object(path) if decompress else compress_object(path) != "skipped"
            stats["converted" if done else "skipped"] += 1
            stats["bytes_before"] += before
            stats["bytes_after"] += path.stat().st_size
    return stats

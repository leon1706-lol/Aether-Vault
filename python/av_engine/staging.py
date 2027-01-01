"""Staging: hashing, chunking and publishing files into the object store, and the status of the working copy."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import click

from av_core.hashing import sha256_python
from av_core.outputmode import current_output_mode
from av_engine.index import Index
from av_engine.pointer import create_pointer, get_pointer_path, is_pointer_file
from .fsutil import atomic_write_json
from .objects import _atomic_publish_object, _replace_or_accept_concurrent_publish
from .repo import find_repo_root, load_config
from .threads import (
    _get_aether_core, _native_threads_configured, _stage_buffer_cap_bytes, configure_native_threads, logger,
)

from . import observe


def _fused_staging_enabled() -> bool:
    """V1.6.0 (WS4.1/WS4.2): one switch for both fused single-read staging paths --
    `aether_core.stage_cdc()` (cut-detection + per-chunk hashing + whole-file hashing + the
    CAS write, one sequential pass) and `aether_core.stage_safetensors()` (header parse +
    per-layer hashing + whole-file hashing + the CAS write, one sequential pass) -- each
    replacing what used to be two-or-three separate full-file read passes (see each
    function's own C++ docstring/comment for the exact before/after). Default on: both are
    pure algorithm, verified byte-for-byte against their legacy counterparts + `hashlib` as
    independent oracles across many file shapes/sizes (tests/test_core.py), unlike the
    SHA-NI/ARM hashing backends (hardware-dependent, can't be verified on every machine this
    ships to) -- this escape hatch exists for diagnosis, not open correctness doubt. Each
    call site still falls back to its own legacy implementation on any exception from the
    fused path (e.g. `stage_safetensors` throws on overlapping layer ranges, which its
    single-pass design cannot represent but the legacy fully-parallel per-layer re-read
    handles fine), so flipping this off never removes correctness, only the read-count win."""
    return os.environ.get("AV_STAGE_FUSED", "").strip().lower() not in ("0", "false", "no")


def hash_file_safe(path: str) -> str:
    aether_core = _get_aether_core()
    if aether_core:
        if not _native_threads_configured:
            # First real use of the extension in this process -- configure its shared
            # thread pool here rather than at every command's entry point, so a command
            # that never hashes anything never pays aether_core's import cost. Idempotent.
            configure_native_threads(find_repo_root())
        try:
            return aether_core.hash_file(path)
        except Exception as exc:
            print(
                f"Warning: aether_core.hash_file failed, using Python fallback: {exc}",
                file=sys.stderr,
            )
    return sha256_python(path)


#: Files up to this size are read once into memory, hashed, and written only when the object
#: is missing: no scratch copy, no wasted write for duplicate content (the bulk of a many-small-
#: files `add`, where every copy is also scanned by real-time antivirus).
_INLINE_PUBLISH_MAX_BYTES = 4 * 1024 * 1024


def _publish_inline(repo_root: Path, fpath: Path) -> str | None:
    """Single-read publish for a file within `_INLINE_PUBLISH_MAX_BYTES`; None when it is larger."""
    with open(fpath, "rb") as src:
        data = src.read(_INLINE_PUBLISH_MAX_BYTES + 1)
    if len(data) > _INLINE_PUBLISH_MAX_BYTES:
        return None
    file_hash = hashlib.sha256(data).hexdigest()
    obj_path = repo_root / ".av" / "objects" / file_hash[:2] / file_hash[2:]
    _atomic_publish_object(obj_path, lambda tmp: tmp.write_bytes(data))
    return file_hash


def hash_and_publish_whole_file(repo_root: Path, fpath: Path, block_hashes: list | None = None) -> str:
    """Hashes `fpath` and, if its content isn't already in the CAS, publishes it there --
    in one read where possible, instead of hash_file_safe() reading the whole file once to
    learn its hash and then a second full read via shutil.copy2 to actually store it (the
    dominant I/O cost for a repo of many small files, which is exactly the shape of the
    commit/add benchmark's own fixture). Returns the whole-file SHA-256.

    Into `block_hashes`, when given, go the hashes of the file's 1 MiB blocks from the same read, where the native module can.

    Files up to `_INLINE_PUBLISH_MAX_BYTES` take `_publish_inline`. A larger file's destination
    name isn't known until it is hashed, so it is written to a temp file first and kept only if
    the object didn't already exist: one read + one write, plus one discarded temp write when
    the content duplicates a stored object.
    """
    inline_hash = _publish_inline(repo_root, fpath)
    if inline_hash is not None:
        return inline_hash
    import uuid  # only the streaming path needs it; core.py's module scope stays light
    aether_core = _get_aether_core()
    if aether_core is not None and hasattr(aether_core, "hash_and_copy"):
        if not _native_threads_configured:
            configure_native_threads(repo_root)
        obj_dir = repo_root / ".av" / "objects"
        # Hash straight into a scratch temp name first -- its final shard directory isn't
        # known until the hash comes back.
        scratch = obj_dir / f".stage-tmp.{uuid.uuid4().hex[:12]}"
        obj_dir.mkdir(parents=True, exist_ok=True)
        try:
            if block_hashes is not None and hasattr(aether_core, "hash_and_copy_blocks"):
                file_hash, listed = aether_core.hash_and_copy_blocks(str(fpath), str(scratch))
                block_hashes.extend(listed)
            else:
                file_hash = aether_core.hash_and_copy(str(fpath), str(scratch))
        except Exception as exc:
            print(
                f"Warning: aether_core.hash_and_copy failed, using Python fallback: {exc}",
                file=sys.stderr,
            )
            scratch.unlink(missing_ok=True)
        else:
            obj_path = repo_root / ".av" / "objects" / file_hash[:2] / file_hash[2:]
            if obj_path.exists():
                scratch.unlink(missing_ok=True)
            else:
                obj_path.parent.mkdir(parents=True, exist_ok=True)
                _replace_or_accept_concurrent_publish(scratch, obj_path)
            return file_hash

    # Pure-Python fallback (no aether_core, or it failed above): still one read, via
    # hashlib updated incrementally as each block is both hashed and written.
    file_hash_obj = hashlib.sha256()
    obj_dir = repo_root / ".av" / "objects"
    obj_dir.mkdir(parents=True, exist_ok=True)
    scratch = obj_dir / f".stage-tmp.{uuid.uuid4().hex[:12]}"
    try:
        with open(fpath, "rb") as src, open(scratch, "wb") as dst:
            while chunk := src.read(8 * 1024 * 1024):
                file_hash_obj.update(chunk)
                dst.write(chunk)
        file_hash = file_hash_obj.hexdigest()
        obj_path = repo_root / ".av" / "objects" / file_hash[:2] / file_hash[2:]
        if obj_path.exists():
            scratch.unlink(missing_ok=True)
        else:
            obj_path.parent.mkdir(parents=True, exist_ok=True)
            _replace_or_accept_concurrent_publish(scratch, obj_path)
        return file_hash
    finally:
        if scratch.exists():
            scratch.unlink(missing_ok=True)


# IMPORTANT — single source of truth for file metadata (Unix epoch).
# These deliberately do NOT use the C++ core: std::filesystem::last_write_time has an
# implementation-defined clock epoch (e.g. 1601 on Windows / 100ns ticks) that does not
# match Python's Unix-epoch st_mtime_ns. Routing some calls through C++ and others through
# Python (e.g. after an aether_core fallback) would store one epoch and compare against the
# other, exact-equality change detection would then flag unchanged files as "modified".
# os.stat is a single cheap syscall, so there is no meaningful speed loss in keeping all
# size/mtime handling in Python and reserving the C++ core for hashing only.
def get_file_meta_safe(path: str) -> dict:
    # One stat() call, not exists()+stat() (two syscalls for the common case where the
    # file exists, which is nearly every call on a real repo) -- V1.5.0 perf work.
    try:
        stat = os.stat(path)
    except OSError:
        return {"exists": False, "size": 0, "mtime_ns": 0}
    return {"exists": True, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def compare_meta_safe(path: str, exp_size: int, exp_mtime: int) -> bool:
    # Mirrors get_file_meta_safe exactly (same Unix-epoch source) so a freshly captured
    # entry always compares equal to itself.
    return meta_matches(path, get_file_meta_safe(path), exp_size, exp_mtime)


def meta_matches(path: str, meta: dict, exp_size: int, exp_mtime: int) -> bool:
    """`compare_meta_safe` for a caller that has already read the file's size and time."""
    if observe.observer is not None:
        observe.observer.file(path, meta)
    return meta["exists"] and meta["size"] == exp_size and meta["mtime_ns"] == exp_mtime


class _Touched:
    """Whether files whose time changed still hold the indexed bytes (`touch`, `cp -r`). Hashes are remembered in
    `.av/touched.json`, read once and written once per scan."""

    def __init__(self, repo_root: Path):
        self.root, self.path = repo_root, repo_root / ".av" / "touched.json"
        self.memo: dict | None = None
        self.dirty = False

    def same(self, rel_path: str, entry: dict) -> bool:
        meta = get_file_meta_safe(str(self.root / rel_path))
        if not meta["exists"] or meta["size"] != entry.get("size"):
            return False
        if self.memo is None:
            try:
                self.memo = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.memo = {}
        stamp = [meta["size"], meta["mtime_ns"]]
        if self.memo.get(rel_path, [])[:2] != stamp:
            self.memo[rel_path] = [*stamp, hash_file_safe(str(self.root / rel_path))]
            self.dirty = True
        return self.memo[rel_path][2] == entry.get("hash")

    def save(self) -> None:
        if self.dirty:
            try:
                atomic_write_json(self.path, self.memo, durable=False)
            except OSError:
                pass  # only a cache: the next look hashes again


# Extensions that benefit from CDC dedup: uncompressed/block-structured formats where a
# small edit only shifts the chunks touching it, not the whole stream. Deliberately NOT
# default-chunked: compressed containers (.parquet, .zip/.gz/.tar/.7z) can rewrite their
# whole stream on any logical edit, so CDC boundaries wouldn't survive. Per-file override
# via the `chunk`/`no-chunk` .avattributes flags (no-chunk always wins).
CHUNKABLE_EXTS = {
    ".pt", ".pth", ".ckpt", ".npz", ".h5", ".hdf5", ".pb", ".msgpack",
    ".bin", ".onnx", ".model", ".arrow", ".feather", ".pkl", ".pickle",
}


def _compute_stage_result(
    repo_root: Path,
    threshold_bytes: int,
    fpath: Path,
    rel_path: str,
    file_type: str,
    existing_entry: dict | None,
    attr_flags: set | None = None,
    write_pointer: bool = True,
) -> dict | None:
    """Pure per-file work for `av add`: hashing, safetensors layer-split, CDC chunking, CAS
    object writes, and pointer-file creation for one path. Touches nothing shared across
    files (every write is namespaced by either `file_hash` via `_atomic_publish_object`'s
    temp+replace, or by `fpath`'s own unique name for the pointer file) and never touches
    `Index` or `click` -- safe to run on a worker thread. Returns None if nothing changed,
    else a result dict for the caller to apply to the index and print, in whatever order
    the caller chooses (V1.5.0: always the original sorted-input order, regardless of which
    worker finished first -- see cmd_staging.py's `add`).
    """
    attr_flags = attr_flags or set()
    meta = get_file_meta_safe(str(fpath))
    if (
        existing_entry
        and meta["exists"]
        and meta["size"] == existing_entry["size"]
        and meta["mtime_ns"] == existing_entry["mtime_ns"]
    ):
        return None
    if is_pointer_file(fpath):
        return None

    if file_type == "artifact" and meta["size"] > threshold_bytes:
        # `file_hash` (the WHOLE-FILE hash) is needed regardless of whether layer-split/
        # chunking below actually fires. For safetensors it's still a genuinely separate
        # read (that split reads the file again anyway for its own per-layer hashing --
        # folding the whole-file hash into that pass too is a real further optimization,
        # just a riskier one this function doesn't take on this session -- see WS4.1's own
        # CHANGELOG entry). For CDC-chunked files, `stage_cdc()` below computes the exact
        # same whole-file hash AS PART OF its single fused pass, so `file_hash` is left
        # unset here and only falls back to a separate `hash_file_safe()` call at the
        # bottom of this branch if nothing already produced one.
        file_hash: str | None = None
        layers: list[dict] = []
        chunks: list[dict] = []

        aether_core = _get_aether_core()
        kind = {".safetensors": "safetensors", ".gguf": "gguf"}.get(Path(rel_path).suffix.lower())
        from av_engine import blocklist

        listing = blocklist.wanted(meta["size"], load_config(repo_root).get("blocklists"))
        pending_layers: dict = {}
        if kind and "no-layer-split" not in attr_flags and aether_core:
            stage_layers = getattr(aether_core, f"stage_{kind}", None)
            split_layers = getattr(aether_core, f"split_and_hash_{kind}", None)
            if _fused_staging_enabled() and stage_layers:
                logger.info(f"Splitting {kind} layers (fused) for {rel_path}...")
                try:
                    objects_dir = repo_root / ".av" / "objects"
                    stage_result = stage_layers(
                        str(fpath), str(objects_dir), _stage_buffer_cap_bytes(), blocklist.MIN_SIZE if listing else 0
                    )
                    pending_layers = {(p["offset"], p["size"]): _Done(p["blocks"]) for p in stage_result["parts"] if "blocks" in p}
                    file_hash = stage_result["whole_hash"]
                    layers = [
                        {"name": p["name"], "hash": p["hash"], "size": p["size"]}
                        for p in stage_result["parts"]
                    ]
                except Exception as exc:
                    logger.warning(f"Fused layer splitting failed for {rel_path}, falling "
                                    f"back to legacy layer splitting: {exc}")
                    layers = []
                    file_hash = None  # must fall through to hash_file_safe() below

            if not layers and listing and kind == "safetensors":
                pending_layers = _start_layer_blocklists(repo_root, fpath)  # no fused pass: a second read beside the split
            if not layers and split_layers:
                logger.info(f"Splitting {kind} layers for {rel_path}...")
                try:
                    layer_results = split_layers(str(fpath))
                    for lr in layer_results:
                        l_hash = lr["hash"]
                        l_size = lr["size"]
                        l_offset = lr["offset"]
                        l_obj_path = repo_root / ".av" / "objects" / l_hash[:2] / l_hash[2:]

                        def _write_layer(tmp_path, _offset=l_offset, _size=l_size):
                            with open(fpath, "rb") as src_f:
                                src_f.seek(_offset)
                                with open(tmp_path, "wb") as dst_f:
                                    remaining = _size
                                    while remaining > 0:
                                        chunk = src_f.read(min(8 * 1024 * 1024, remaining))
                                        if not chunk:  # pragma: no cover - source shrank mid-copy (race)
                                            break
                                        dst_f.write(chunk)
                                        remaining -= len(chunk)

                        _atomic_publish_object(l_obj_path, _write_layer)
                        layers.append({"name": lr["name"], "hash": l_hash, "size": l_size})
                except Exception as exc:
                    logger.warning(f"Layer splitting failed for {rel_path}, falling back to whole-file: {exc}")

        if not layers:
            suffix = Path(rel_path).suffix.lower()
            core_cdc = _get_aether_core()
            # `chunk` in .avattributes force-enables CDC for a glob regardless of extension;
            # `no-chunk` still wins when both are set -- safety over the opt-in.
            cdc_eligible = (
                (suffix in CHUNKABLE_EXTS or "chunk" in attr_flags)
                and "no-chunk" not in attr_flags
                and core_cdc is not None
            )
            if (
                cdc_eligible
                and _fused_staging_enabled()
                and hasattr(core_cdc, "stage_cdc")
            ):
                logger.info(f"Content-defined chunking (fused) for {rel_path}...")
                try:
                    objects_dir = repo_root / ".av" / "objects"
                    stage_result = core_cdc.stage_cdc(str(fpath), str(objects_dir))
                    file_hash = stage_result["whole_hash"]
                    chunks = [
                        {"hash": p["hash"], "size": p["size"], "offset": p["offset"]}
                        for p in stage_result["parts"]
                    ]
                except Exception as exc:
                    logger.warning(f"Fused chunking failed for {rel_path}, falling back to "
                                    f"legacy chunking: {exc}")
                    chunks = []
                    file_hash = None  # must fall through to hash_file_safe() below

            if cdc_eligible and not chunks and hasattr(core_cdc, "chunk_and_hash_file"):
                logger.info(f"Content-defined chunking for {rel_path}...")
                try:
                    chunk_results = core_cdc.chunk_and_hash_file(str(fpath))
                    for cr in chunk_results:
                        c_hash = cr["hash"]
                        c_size = cr["size"]
                        c_offset = cr["offset"]
                        c_obj_path = repo_root / ".av" / "objects" / c_hash[:2] / c_hash[2:]

                        def _write_chunk(tmp_path, _offset=c_offset, _size=c_size):
                            with open(fpath, "rb") as src_f:
                                src_f.seek(_offset)
                                with open(tmp_path, "wb") as dst_f:
                                    remaining = _size
                                    while remaining > 0:
                                        block = src_f.read(min(8 * 1024 * 1024, remaining))
                                        if not block:  # pragma: no cover - source shrank mid-copy (race)
                                            break
                                        dst_f.write(block)
                                        remaining -= len(block)

                        _atomic_publish_object(c_obj_path, _write_chunk)
                        chunks.append({"hash": c_hash, "size": c_size, "offset": c_offset})
                except Exception as exc:
                    logger.warning(f"Chunking failed for {rel_path}, falling back to whole-file: {exc}")
                    chunks = []

        # The block hashes of a whole file are read in the pool while this thread hashes and copies the same bytes, so the list costs
        # almost no wall time.
        pending_blocks = None
        if file_hash is None and not layers and not chunks:
            listed: list | None = [] if listing else None
            file_hash = hash_and_publish_whole_file(repo_root, fpath, listed)  # one read: the object, its hash and its list
            if listing:
                pending_blocks = _Done(listed) if listed else _start_blocklist(repo_root, fpath, meta["size"])
        elif not layers and not chunks:
            pending_blocks = _start_blocklist(repo_root, fpath, meta["size"])
        if file_hash is None:
            file_hash = hash_file_safe(str(fpath))

        if not layers and not chunks:
            import shutil  # V1.6.0 (WS2.1): only a large artifact that didn't layer-split
                            # or CDC-chunk reaches this -- never worth core.py's own module
                            # scope, which every status/add pays for.
            obj_path = repo_root / ".av" / "objects" / file_hash[:2] / file_hash[2:]
            _atomic_publish_object(obj_path, lambda tmp: shutil.copy2(fpath, tmp))

        if write_pointer:
            ptr_path = get_pointer_path(fpath)
            ptr_content = create_pointer(fpath, file_hash, meta["size"])
            with open(ptr_path, "w") as ptr_f:
                ptr_f.write(ptr_content)

        blocks = _attach_blocklists(repo_root, fpath, file_hash, meta["size"], layers, chunks, pending_blocks, pending_layers)
        split_desc = (
            f"{len(layers)} layers" if layers
            else (f"{len(chunks)} chunks" if chunks else "whole-file")
        )
        return {
            "rel_path": rel_path, "hash": file_hash, "size": meta["size"],
            "mtime_ns": meta["mtime_ns"], "file_type": file_type,
            "pointer": rel_path + ".av-pointer" if write_pointer else None, "layers": layers, "chunks": chunks, "blocks": blocks,
            "message": f"Staged [ARTIFACT] {rel_path} (LFS, {split_desc})",
        }

    # Plain code/small-artifact file: no split candidate, so this is exactly the case
    # hash_and_publish_whole_file exists for -- one read instead of hash_file_safe's read
    # followed by a second full read via shutil.copy2.
    from av_engine import blocklist

    listed: list | None = [] if blocklist.wanted(meta["size"], load_config(repo_root).get("blocklists")) else None
    file_hash = hash_and_publish_whole_file(repo_root, fpath, listed)
    return {
        "rel_path": rel_path, "hash": file_hash, "size": meta["size"],
        "mtime_ns": meta["mtime_ns"], "file_type": file_type, "pointer": None,
        "layers": [], "chunks": [], "blocks": _attach_blocklists(repo_root, fpath, file_hash, meta["size"], [], [],
                                                                 _Done(listed) if listed else None),
        "message": f"Staged [{file_type.upper()}] {rel_path}",
    }


class _Done:
    """A value where a caller takes a computation still running. `concurrent.futures` costs an import that a small `add` feels."""

    def __init__(self, value) -> None:
        self.value = value

    def result(self):
        return self.value


def _start_blocklist(repo_root: Path, fpath: Path, size: int):
    """Starts hashing the blocks of a whole file on a helper thread, or returns None when it needs no list."""
    from av_engine import blocklist

    if not blocklist.wanted(size, load_config(repo_root).get("blocklists")):
        return None
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(blocklist.hash_region, fpath, 0, size)
    pool.shutdown(wait=False)
    return future


def _start_layer_blocklists(repo_root: Path, fpath: Path) -> dict:
    """For a safetensors file: {(offset, size): block hashes being computed} of every large tensor, so that they are read
    while the layers are staged and not a second time afterwards. Empty when lists are off or the header does not read."""
    from av_engine import blocklist

    try:
        if not blocklist.wanted(fpath.stat().st_size, load_config(repo_root).get("blocklists")):
            return {}
        with open(fpath, "rb") as handle:
            length = int.from_bytes(handle.read(8), "little")
            if length > blocklist.MAX_HEADER:
                return {}
            header = json.loads(handle.read(length))
        regions = [(8 + length + begin, end - begin) for name, info in header.items() if name != "__metadata__"
                   for begin, end in [info["data_offsets"]]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1)
    futures = {(at, size): pool.submit(blocklist.hash_region, fpath, at, size) for at, size in regions if size > blocklist.MIN_SIZE}
    pool.shutdown(wait=False)
    return futures


def _publish_blocklist(repo_root: Path, fpath: Path, object_id: str, offset: int, size: int, hashes=None,
                       extra: dict | None = None) -> str | None:
    """Stores the checksum list of one object region in the CAS and returns its digest, or None when it cannot be made: a
    list is only a hint, so a failure here never fails staging. `hashes` is a started computation of the block hashes."""
    from av_engine import blocklist

    try:
        digest, data = blocklist.build(object_id, size, hashes.result() if hashes is not None else blocklist.hash_region(fpath, offset, size),
                                       extra)
        _atomic_publish_object(repo_root / ".av" / "objects" / digest[:2] / digest[2:], lambda tmp: Path(tmp).write_bytes(data))
        return digest
    except Exception as exc:
        logger.warning(f"No checksum list for {fpath.name}: {exc}")
        return None


def _attach_blocklists(repo_root: Path, fpath: Path, file_hash: str, size: int, layers: list, chunks: list, pending=None, pending_layers=None) -> str | None:
    """Gives every layer over the size limit a `blocks` key and returns the list digest for a whole file, if it needs one.
    Chunks are at most 8 MiB and never get a list, but a chunked archive gets one for its member index, and a GGUF file one
    for its tensor index, however it is split."""
    from av_engine import blocklist

    setting = load_config(repo_root).get("blocklists")
    archive = not layers and blocklist.wanted(size, setting) and blocklist.is_archive(fpath)
    gguf = fpath.suffix.lower() == ".gguf" and blocklist.wanted(size, setting)
    if (chunks and not (archive or gguf)) or not blocklist.enabled(setting):
        return None
    if layers:
        offset = 0
        for layer in layers:
            if blocklist.wanted(layer["size"], setting):
                digest = _publish_blocklist(repo_root, fpath, layer["hash"], offset, layer["size"],
                                            (pending_layers or {}).get((offset, layer["size"])))
                if digest:
                    layer[blocklist.KEY] = digest
            offset += layer["size"]
        if not gguf:
            return None
    if not blocklist.wanted(size, setting):
        return None
    name = "gguf" if gguf else "archive"
    index = blocklist.gguf_index(fpath) if gguf else blocklist.archive_index(fpath) if archive else None
    if (chunks or layers) and index is None:
        return None
    return _publish_blocklist(repo_root, fpath, file_hash, 0, size, pending, None if index is None else {name: index})


def apply_stage_result(idx: Index, result: dict, quiet: bool = False) -> None:
    """Applies one `_compute_stage_result()` result to the index and prints its message --
    the only part of staging that touches shared state, so callers (sequential or the
    parallel `add` in cmd_staging.py) always run this on the main thread, one result at a
    time, in whatever order they've chosen (V1.5.0: original sorted-input order)."""
    old = idx.entries.get(result["rel_path"])
    keep_old_shape = bool(old) and old.get("hash") == result["hash"] and not old.get("blocks") \
        and not any(layer.get("blocks") for layer in old.get("layers") or [])
    if keep_old_shape:
        # The same bytes staged again must not become a new version only because they now get a checksum list.
        result = {**result, "blocks": None, "layers": [{k: v for k, v in layer.items() if k != "blocks"} for layer in result["layers"]]}
    idx.add_entry(
        result["rel_path"], result["hash"], result["size"], result["mtime_ns"],
        result["file_type"], result["pointer"], auto_save=False,
    )
    if result["layers"]:
        idx.entries[result["rel_path"]]["layers"] = result["layers"]
    if result["chunks"]:
        idx.entries[result["rel_path"]]["chunks"] = result["chunks"]
    if result.get("blocks"):
        idx.entries[result["rel_path"]]["blocks"] = result["blocks"]
    if not quiet and current_output_mode() != "json":
        click.secho(result["message"], fg="green")


def stage_one_file(
    repo_root: Path,
    idx: Index,
    threshold_bytes: int,
    fpath: Path,
    rel_path: str,
    attr_flags: set | None = None,
    quiet: bool = False,
) -> bool:
    """Hashes and stores a single file's current content and records it in the index.
    Returns whether anything actually changed. Thin sequential wrapper around
    `_compute_stage_result`/`apply_stage_result` -- kept as the one entry point every
    existing caller (plugins, `av watch`, `av stash push`, tests) already uses; the
    parallel `add` path in cmd_staging.py calls the two halves directly instead."""
    file_type = idx.classify_file(rel_path)
    result = _compute_stage_result(
        repo_root, threshold_bytes, fpath, rel_path, file_type, idx.get_entry(rel_path), attr_flags
    )
    if result is None:
        return False
    apply_stage_result(idx, result, quiet)
    return True

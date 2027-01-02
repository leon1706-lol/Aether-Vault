"""Artifact-aware comparison of two commits for `av diff`: renames, stored bytes, chunk/layer reuse, safetensors
tensors, binary differences and text diffs. Stdlib only; tensor shapes come from the stored header layer."""
from __future__ import annotations

import difflib
import json
from collections.abc import Iterator
from pathlib import Path

from av_engine import semdiff
from av_engine import gguf_header
from av_engine import objstore

TEXT_DIFF_MAX_BYTES = 2 * 1024 * 1024
TEXT_DIFF_MAX_LINES = 400
HEADER_LAYER = "__header__"


def units(entry: dict) -> tuple[str, list[tuple[str, int]]]:
    """(kind, [(hash, size)]) of the stored pieces of one file, in file order."""
    for kind in ("chunks", "layers"):
        if entry.get(kind):
            return kind, [(u["hash"], u.get("size", 0)) for u in entry[kind]]
    return "file", [(entry.get("hash", ""), entry.get("size") or 0)]


def _stored(repo_root: Path, digest: str) -> Path | None:
    path = objstore.object_file(repo_root, digest)
    return path if path.is_file() else None


def _stream(repo_root: Path, pieces: list[tuple[str, int]]) -> Iterator[bytes]:
    for digest, _ in pieces:
        yield from objstore.iter_object(objstore.object_file(repo_root, digest))


def first_difference(repo_root: Path, old: dict, new: dict) -> int | None:
    """Offset of the first byte that differs; None when the objects are not all local."""
    a, b = units(old)[1], units(new)[1]
    skip = offset = 0
    while skip < min(len(a), len(b)) and a[skip][0] == b[skip][0]:
        offset += a[skip][1]
        skip += 1
    a, b = a[skip:], b[skip:]
    if any(_stored(repo_root, digest) is None for digest, _ in a + b):
        return None
    left, right = _stream(repo_root, a), _stream(repo_root, b)
    x = y = b""
    while True:
        x = x or next(left, b"")
        y = y or next(right, b"")
        if not x or not y:
            return offset
        n = min(len(x), len(y))
        if x[:n] != y[:n]:
            return offset + next(i for i in range(n) if x[i] != y[i])
        offset += n
        x, y = x[n:], y[n:]


def _header(repo_root: Path, entry: dict) -> dict:
    """{tensor: (dtype, shape)} from the stored safetensors or GGUF header layer ({} when unavailable)."""
    digest = next((u["hash"] for u in entry.get("layers") or [] if u.get("name") == HEADER_LAYER), None)
    if digest is None or _stored(repo_root, digest) is None:
        return {}
    try:
        raw = b"".join(objstore.iter_object(objstore.object_file(repo_root, digest)))
        if raw.startswith(gguf_header.MAGIC):
            return gguf_header.tensors(raw)
        header = json.loads(raw[8:])
        return {name: (info["dtype"], info["shape"]) for name, info in header.items() if name != "__metadata__"}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def tensor_changes(repo_root: Path, old: dict, new: dict) -> dict | None:
    """Per-tensor comparison of two layer-split entries (safetensors or GGUF)."""
    if not (old.get("layers") or new.get("layers")):
        return None
    before = {u["name"]: u for u in old.get("layers") or [] if u["name"] != HEADER_LAYER}
    after = {u["name"]: u for u in new.get("layers") or [] if u["name"] != HEADER_LAYER}
    shapes_a, shapes_b = _header(repo_root, old), _header(repo_root, new)

    def row(name: str) -> dict:
        a, b = shapes_a.get(name, (None, None)), shapes_b.get(name, (None, None))
        return {"name": name, "dtype_before": a[0], "dtype_after": b[0], "shape_before": a[1], "shape_after": b[1],
                "bytes": (after.get(name) or before[name]).get("size", 0)}

    changed = [row(n) for n in sorted(set(before) & set(after))
               if before[n]["hash"] != after[n]["hash"] or shapes_a.get(n) != shapes_b.get(n)]
    return {"added": [row(n) for n in sorted(set(after) - set(before))],
            "removed": [row(n) for n in sorted(set(before) - set(after))],
            "changed": changed, "unchanged": len(set(before) & set(after)) - len(changed),
            "changed_bytes": sum(r["bytes"] for r in changed)}


def _text(repo_root: Path, entry: dict) -> list[str] | None:
    """The file's lines when it is small UTF-8 text whose objects are local, else None."""
    pieces = units(entry)[1]
    if (entry.get("size") or 0) > TEXT_DIFF_MAX_BYTES or any(_stored(repo_root, d) is None for d, _ in pieces):
        return None
    data = b"".join(_stream(repo_root, pieces))
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return None


def _describe(repo_root: Path, path: str, old: dict, new: dict, status: str, known: set[str]) -> dict:
    kind, pieces = units(new) if new else units(old)
    old_hashes = {digest for digest, _ in units(old)[1]} if old else set()
    reused = [(d, s) for d, s in pieces if d in old_hashes] if old and new else []
    size_before, size_after = (old or {}).get("size") or 0, (new or {}).get("size") or 0
    row: dict = {
        "path": path, "status": status, "size_before": size_before, "size_after": size_after,
        "size_delta": size_after - size_before,
        "stored_new_bytes": sum(s for d, s in dict(pieces).items() if d not in known) if new else 0,
        "units": kind, "total_units": len(pieces), "reused_units": len(reused),
        "reused_bytes": sum(s for _, s in reused),
        "reused_pct": round(sum(s for _, s in reused) / size_after, 4) if size_after else 0.0,
        "sha256_before": (old or {}).get("hash"), "sha256_after": (new or {}).get("hash"),
    }
    if status != "modified":
        return row
    tensors = tensor_changes(repo_root, old, new)
    if tensors:
        row["tensors"] = tensors
        return row
    a, b = _text(repo_root, old), _text(repo_root, new)
    if a is not None and b is not None:
        lines = list(difflib.unified_diff(a, b, f"a/{path}", f"b/{path}"))
        row["text_diff"] = "".join(x if x.endswith("\n") else x + "\n" for x in lines[:TEXT_DIFF_MAX_LINES])
        row["text_diff_truncated"] = len(lines) > TEXT_DIFF_MAX_LINES
    else:
        row["first_difference"] = first_difference(repo_root, old, new)
    return row


def _renames(old_tree: dict, new_tree: dict) -> list[dict]:
    gone: dict[str, list[str]] = {}
    for path in sorted(set(old_tree) - set(new_tree)):
        gone.setdefault(old_tree[path].get("hash"), []).append(path)
    return [{"from": gone[digest].pop(0), "to": path} for path in sorted(set(new_tree) - set(old_tree))
            if gone.get(digest := new_tree[path].get("hash"))]


def _selected(tree: dict, paths) -> dict:
    wanted = [p.replace("\\", "/").rstrip("/") for p in paths]
    return {rel: e for rel, e in tree.items() if any(p in (".", rel) or rel.startswith(p + "/") for p in wanted)}


def compare_trees(repo_root: Path, old_tree: dict, new_tree: dict, paths=()) -> dict:
    """`diff_trees` plus `files.renamed`, `artifacts` (one row per differing file) and `storage`."""
    if paths:
        old_tree, new_tree = _selected(old_tree, paths), _selected(new_tree, paths)
    result = semdiff.diff_trees(old_tree, new_tree)
    renamed = _renames(old_tree, new_tree)
    result["files"]["renamed"] = renamed
    moved_from, moved_to = {r["from"] for r in renamed}, {r["to"]: r["from"] for r in renamed}
    known = {digest for entry in old_tree.values() for digest, _ in units(entry)[1]}
    rows = []
    for path in sorted((set(new_tree) | set(old_tree)) - moved_from):
        old, new = old_tree.get(path), new_tree.get(path)
        if path in moved_to:
            old, status = old_tree[moved_to[path]], "renamed"
        elif old is None:
            status = "added"
        elif new is None:
            status = "removed"
        elif old.get("hash") != new.get("hash"):
            status = "modified"
        else:
            continue
        row = _describe(repo_root, path, old or {}, new or {}, status, known)
        if status == "renamed":
            row["renamed_from"] = moved_to[path]
        rows.append(row)
    result["artifacts"] = rows
    result["storage"] = {"logical_delta": result["totals"]["bytes_after"] - result["totals"]["bytes_before"],
                         "stored_new_bytes": sum(r["stored_new_bytes"] for r in rows)}
    return result


def compare_commits(repo_root: Path, a: str | None = None, b: str | None = None, paths=()) -> dict:
    """Commits A against B. With only B (or neither: HEAD), B against its parent. Raises `ValueError` for an
    unknown revision."""
    from av_engine.handoff import _commit_parent, load_commit, resolve_head
    from av_engine.materialize import resolve_rev

    def commit(ref: str) -> dict:
        found = load_commit(repo_root, resolve_rev(repo_root, ref))
        if found is None:
            raise ValueError(f"Unknown ref or commit: {ref}")
        return found

    head_hash = resolve_head(repo_root)[1]
    if b is not None:
        new = commit(b)
    else:
        new = (load_commit(repo_root, head_hash) if head_hash else None) or {}
    old: dict = commit(a) if a is not None else {}
    if a is None:
        parent = _commit_parent(new or None)
        old = (load_commit(repo_root, parent) if parent else None) or {}
    result = compare_trees(repo_root, old.get("tree", {}), new.get("tree", {}), paths)
    result["base"], result["target"] = old.get("hash"), new.get("hash")
    result["summary"] = semdiff.human_summary(result)
    return result


def compare_working(repo_root: Path, paths=()) -> dict:
    """HEAD against the tracked files as they are now, added or not. The index is not changed; `target` is None."""
    from av_engine import attributes
    from av_engine.handoff import load_commit, resolve_head
    from av_engine.index import Index
    from av_engine.repo import load_config
    from av_engine.staging import stage_one_file
    from av_engine.status import compute_status

    head_hash = resolve_head(repo_root)[1]
    head = (load_commit(repo_root, head_hash) if head_hash else None) or {}
    idx = Index(repo_root)
    _, modified, deleted, _ = compute_status(repo_root, idx)
    threshold = load_config(repo_root).get("lfs_threshold_mb", 50) * 1024 * 1024
    rules = attributes.load_attributes(repo_root)
    for rel in modified:  # stored as `add` would, in this in-memory index only
        stage_one_file(repo_root, idx, threshold, repo_root / rel, rel, attributes.flags_for(rules, rel))
    for rel in deleted:
        del idx.entries[rel]
    result = compare_trees(repo_root, head.get("tree", {}), idx.entries, paths)
    result["base"], result["target"] = head.get("hash"), None
    result["summary"] = semdiff.human_summary(result)
    return result


def compare_staged(repo_root: Path, paths=()) -> dict:
    """HEAD against the index: what `av commit` would record now. `target` is None."""
    from av_engine.handoff import load_commit, resolve_head
    from av_engine.index import Index

    head_hash = resolve_head(repo_root)[1]
    head = (load_commit(repo_root, head_hash) if head_hash else None) or {}
    result = compare_trees(repo_root, head.get("tree", {}), Index(repo_root).entries, paths)
    result["base"], result["target"] = head.get("hash"), None
    result["summary"] = semdiff.human_summary(result)
    return result

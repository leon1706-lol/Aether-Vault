"""Part of the registry server: trees."""


import base64
import collections
import hashlib
import json
import re
from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from ..models import DBTree
from fastapi import HTTPException
from .limits import MAX_COMPONENT_LEN, MAX_JSON_DEPTH, MAX_PATH_DEPTH, MAX_PATH_LEN, MAX_PIECES, MAX_TREE_ENTRIES
from av_core.refnames import validate_ref_name as _validate_ref_name
from av_core.relpath import rel_path_problem
from sqlalchemy import select


class RefUpdate(BaseModel):
    commit_hash: str
    # Optional/additive: when set, update_ref only advances the ref if its CURRENT
    # commit_hash equals expected_hash -- compare-and-swap instead of last-write-wins.
    expected_hash: Optional[str] = None
    # v1.9.0, additive: "branch" (default) or "tag". A tag is immutable unless `force`;
    # `meta` carries an annotated tag's tagger/time/message.
    kind: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None
    force: bool = False
    # v1.15.0, additive: advance only if the ref does not exist yet; otherwise 409 ref_race.
    create: bool = False


# Ref names end up as filesystem paths in the legacy CASStorage fallback
# (refs_dir / ref_name). Because the route uses {ref_name:path}, a raw value like
# "../../etc/passwd" would otherwise escape the data directory (path traversal / LFI).
# The rule is shared with the CLI (`av_cli.refnames`), so both sides reject the same names.
def validate_ref_name(ref_name: str) -> str:
    try:
        return _validate_ref_name(ref_name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid ref name")


# ---------------------------------------------------------------------------
# Merkle Tree builder
# ---------------------------------------------------------------------------

_HEX64 = re.compile(r"^[a-f0-9]{64}$")


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _piece_problem(piece: Any, with_offset: bool) -> str | None:
    if not isinstance(piece, dict) or not isinstance(piece.get("hash"), str) or not _HEX64.match(piece["hash"]):
        return "a layer or chunk without a valid hash"
    if "size" in piece and not _is_count(piece["size"]):
        return "a layer or chunk with an invalid size"
    if "offset" in piece and not _is_count(piece["offset"]):
        return "a layer or chunk with an invalid offset"
    if "name" in piece and (not isinstance(piece["name"], str) or len(piece["name"]) > 1024):
        return "a layer with an invalid name"
    if "blocks" in piece and not (isinstance(piece["blocks"], str) and _HEX64.match(piece["blocks"])):
        return "a layer or chunk with an invalid checksum list"
    return None


def tree_problem(tree: Any) -> str | None:
    """Why a flat `path -> entry` commit tree is refused, or None. Runs before any recursion or
    database work, so malformed input costs one pass and never an exception."""
    if not isinstance(tree, dict):
        return "tree is not an object"
    if len(tree) > MAX_TREE_ENTRIES:
        return "tree has too many entries"
    dirs: set[str] = set()
    for path, info in tree.items():
        why = rel_path_problem(path, windows=False, max_len=MAX_PATH_LEN, max_depth=MAX_PATH_DEPTH,
                               max_component=MAX_COMPONENT_LEN)
        if why:
            return f"path {str(path)[:80]!r}: {why}"
        parts = path.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
        if isinstance(info, str):  # legacy code format: just the hash
            if not _HEX64.match(info):
                return f"entry {path[:80]!r}: invalid hash"
            continue
        if not isinstance(info, dict) or not isinstance(info.get("hash"), str) or not _HEX64.match(info["hash"]):
            return f"entry {path[:80]!r}: missing or invalid hash"
        if "size" in info and not _is_count(info["size"]):
            return f"entry {path[:80]!r}: invalid size"
        if "type" in info and (not isinstance(info["type"], str) or len(info["type"]) > 32):
            return f"entry {path[:80]!r}: invalid type"
        if "blocks" in info and not (isinstance(info["blocks"], str) and _HEX64.match(info["blocks"])):
            return f"entry {path[:80]!r}: invalid blocks"
        for key in ("layers", "chunks"):
            pieces = info.get(key, [])
            if not isinstance(pieces, list) or len(pieces) > MAX_PIECES:
                return f"entry {path[:80]!r}: invalid {key}"
            for piece in pieces:
                why = _piece_problem(piece, key == "chunks")
                if why:
                    return f"entry {path[:80]!r}: {why}"
    clash = dirs.intersection(tree)
    if clash:
        return f"path {sorted(clash)[0][:80]!r} is both a file and a directory"
    return None


def json_problem(value: Any, *, max_depth: int = MAX_JSON_DEPTH, max_nodes: int = 100_000) -> str | None:
    """Refuses JSON nested deeper than `max_depth` or with more than `max_nodes` values (iterative, no recursion)."""
    stack = [(value, 1)]
    seen = 0
    while stack:
        item, depth = stack.pop()
        seen += 1
        if seen > max_nodes:
            return "too many values"
        if depth > max_depth:
            return "nested too deeply"
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return None


def _file_entry(name: str, info: Any) -> Dict[str, Any]:
    # Support both flat-tree format {"hash":..., "size":..., "type":...}
    # and legacy code/artifacts split format (just a plain hash string).
    if isinstance(info, str):
        info = {"hash": info, "size": 0, "type": "code"}
    return {
        "name": name,
        "child_hash": None,
        "obj_hash": info.get("hash"),
        "type": info.get("type", "file"),
        "size": info.get("size", 0),
        "layers": info.get("layers", []),
        "chunks": info.get("chunks", []),
        # Only when present, so the tree hash of an entry without a checksum list is the one it always had.
        **({"blocks": info["blocks"]} if info.get("blocks") else {}),
    }


async def build_merkle_tree(db: AsyncSession, tree_data: Dict[str, Any],
                            cas_tenant_id: str | None = None) -> str:
    """Converts the flat path→info dict (from a commit) into a content-addressed Merkle Tree
    stored in DBTree rows and returns the root tree hash. Iterative, bottom-up: depth costs a
    list, never the interpreter stack. The input must have passed `tree_problem`.
    `cas_tenant_id`: None under `shared` isolation (the existence check stays global);
    under `isolated`, scoped to the caller's tenant so tenant B never skips creating its
    own tree rows just because tenant A has identical content."""
    root: Dict[str, Any] = {}
    for path, info in tree_data.items():
        parts = path.split("/")
        cur = root
        for name in parts[:-1]:
            cur = cur.setdefault(name, {"dir": {}})["dir"]
        cur[parts[-1]] = {"info": info}

    order: List[Dict[str, Any]] = []
    stack: List[tuple] = [(root, False)]
    while stack:
        directory, expanded = stack.pop()
        if expanded:
            order.append(directory)
            continue
        stack.append((directory, True))
        stack.extend((node["dir"], False) for node in directory.values() if "dir" in node)

    hashes: Dict[int, str] = {}
    for directory in order:
        entries = []
        for name, node in sorted(directory.items()):
            if "dir" in node:
                entries.append({"name": name, "child_hash": hashes[id(node["dir"])], "obj_hash": None,
                                "type": "tree", "size": 0})
            else:
                entries.append(_file_entry(name, node["info"]))
        hashes[id(directory)] = await _store_tree(db, entries, cas_tenant_id)
    return hashes[id(root)]


async def _store_tree(db: AsyncSession, entries: List[Dict[str, Any]], cas_tenant_id: str | None) -> str:
    tree_content = json.dumps(entries, sort_keys=True)
    tree_hash = hashlib.sha256(tree_content.encode()).hexdigest()

    tree_exists_stmt = select(DBTree).where(DBTree.tree_hash == tree_hash)
    if cas_tenant_id is not None:
        tree_exists_stmt = tree_exists_stmt.where(DBTree.tenant_id == cas_tenant_id)
    result = await db.execute(tree_exists_stmt.limit(1))
    if not result.first():
        for entry in entries:
            db.add(
                DBTree(
                    tree_hash=tree_hash,
                    path_name=entry["name"],
                    child_tree_hash=entry["child_hash"],
                    object_hash=entry["obj_hash"],
                    type=entry["type"],
                    size=entry["size"],
                    layers=entry.get("layers", []),
                    chunks=entry.get("chunks", []),
                    blocks=entry.get("blocks"),
                )
            )
        await db.flush()

    return tree_hash


def _payload_out(payload: Optional[bytes]) -> Optional[str]:
    return base64.b64encode(payload).decode("ascii") if payload else None


async def resolve_trees(db: AsyncSession, root_hashes: list) -> dict:
    """Multi-root form of tree resolution -- one batched, per-depth-level query ACROSS all
    roots at once, instead of a completely separate independent BFS per root. `resolve_tree`
    below is the single-root convenience wrapper; this is the one real implementation both
    it and `list_commits`'s `include_layers=true` share.

    V1.6.0 (WS5.7): `list_commits(include_layers=true)` used to call the single-root
    resolver once per commit on the page (up to `limit` -- default 50 -- fully independent
    tree walks, each paying its own per-depth round trips), even though sibling commits on
    the same branch overwhelmingly share large, unchanged interior subtrees by construction
    (that's the whole point of a Merkle tree). This resolves every root on the page in one
    shared traversal: a tree_hash reachable from more than one root is fetched from the DB
    exactly once per depth level, attributed back to every root it's actually reachable
    from, not re-fetched per root.

    Returns `{root_hash: tree_data}` for every hash in `root_hashes` (an empty dict for a
    falsy/duplicate/unresolvable entry).
    """
    results: dict = {rh: {} for rh in root_hashes}
    # (root_id, tree_hash, path_prefix) -- root_id lets one shared BFS attribute each leaf
    # back to every root that reaches it.
    frontier: list = [(rh, rh, "") for rh in dict.fromkeys(root_hashes) if rh]
    while frontier:
        hashes_needed = {th for _, th, _ in frontier}
        rows = (
            await db.execute(select(DBTree).where(DBTree.tree_hash.in_(list(hashes_needed))))
        ).scalars().all()
        rows_by_hash: Dict[str, list] = {}
        for r in rows:
            rows_by_hash.setdefault(r.tree_hash, []).append(r)

        next_frontier: list = []
        for root_id, th, prefix in frontier:
            for entry in rows_by_hash.get(th, []):
                full_path = f"{prefix}/{entry.path_name}" if prefix else entry.path_name
                if entry.child_tree_hash:
                    next_frontier.append((root_id, entry.child_tree_hash, full_path))
                else:
                    results[root_id][full_path] = {
                        "hash": entry.object_hash,
                        "size": entry.size,
                        "type": entry.type,
                        "layers": entry.layers or [],
                        "chunks": getattr(entry, "chunks", None) or [],
                        **({"blocks": entry.blocks} if getattr(entry, "blocks", None) else {}),
                    }
        frontier = next_frontier
    return results


async def resolve_tree(db: AsyncSession, root_hash: str) -> dict:
    """Single-root convenience wrapper around `resolve_trees` -- see that function's
    docstring for the real (level-order, batched-per-depth) implementation both share."""
    if not root_hash:
        return {}
    return (await resolve_trees(db, [root_hash])).get(root_hash, {})


# V1.6.0 (WS5.5): every push's anomaly detector resolves BOTH the parent commit's tree and
# the new commit's tree -- and on a normal sequential push history, "the parent's tree" is
# almost always the exact same root_tree_hash that WAS "the new tree" one push ago. A
# per-process, bounded LRU means that common case only ever resolves each tree once,
# regardless of how many times it's looked up across a session of pushes. Content-addressed
# by construction (a given root_tree_hash always resolves to the exact same dict, forever),
# so there is no staleness case to invalidate against -- unlike the Bloom Filter's fail-open
# caching, this is an exact cache, not an approximation. Keyed by hash alone (not per-tenant)
# since DBTree rows themselves are never tenant-scoped even under AV_CAS_ISOLATION=isolated.
_TREE_CACHE_MAX = 256
_tree_cache: "collections.OrderedDict[str, dict]" = collections.OrderedDict()


async def _resolve_tree_cached(db: AsyncSession, root_hash: str) -> dict:
    cached = _tree_cache.get(root_hash)
    if cached is not None:
        _tree_cache.move_to_end(root_hash)
        return cached
    tree = await resolve_tree(db, root_hash)
    _tree_cache[root_hash] = tree
    _tree_cache.move_to_end(root_hash)
    while len(_tree_cache) > _TREE_CACHE_MAX:
        _tree_cache.popitem(last=False)
    return tree


def _full_parents(parent_hash: Optional[str], extra_parents_json: Optional[str]) -> List[str]:
    """Reconstructs a commit's complete parents list from the DB columns.

    parent_hash holds parents[0]; merge commits store the rest in extra_parents as a JSON
    array string. Tolerates corrupt/absent JSON (returns just the primary parent) so one
    bad row can't 500 the whole dashboard.
    """
    parents = [parent_hash] if parent_hash else []
    if extra_parents_json:
        try:
            extras = json.loads(extra_parents_json)
            if isinstance(extras, list):
                parents.extend(extras)
        except (ValueError, TypeError):
            pass
    return parents


def _signature_out(raw: Optional[str]) -> Optional[dict]:
    """Decodes a stored signature blob for API responses; corrupt JSON degrades to None
    so one bad row can't 500 commit reads."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (ValueError, TypeError):
        return None


_DATASET_EXTS = {".parquet", ".csv", ".h5", ".hdf5", ".npz", ".npy", ".arrow",
                 ".jsonl", ".tfrecord", ".wav", ".flac"}


def _summarize_tree_diff(old_tree: dict, new_tree: dict) -> dict:
    """A server-OWNED semantic summary for the run-detail endpoint — deliberately NOT
    importing av_engine/semdiff.py (the server does not depend on the engine).
    Independently re-implemented but algorithmically identical, proven so by a shared
    golden fixture test so the two can never silently drift apart."""
    old_tree = old_tree or {}
    new_tree = new_tree or {}
    old_keys, new_keys = set(old_tree), set(new_tree)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    changed = sorted(
        p for p in (old_keys & new_keys)
        if (old_tree.get(p) or {}).get("hash") != (new_tree.get(p) or {}).get("hash")
    )

    def _layer_map(entry: dict) -> dict:
        return {l["name"]: l["hash"] for l in (entry.get("layers") or [])}

    def _chunk_hashes(entry: dict) -> set:
        return {c["hash"] for c in (entry.get("chunks") or [])}

    models = []
    for path in sorted(old_keys | new_keys):
        entry = new_tree.get(path) or {}
        if not entry.get("layers"):
            continue
        parent_entry = old_tree.get(path) or {}
        pmap, nmap = _layer_map(parent_entry), _layer_map(entry)
        moved = [name for name, h in nmap.items() if pmap.get(name) != h]
        total = len(nmap) or 1
        size_by_name = {l["name"]: l.get("size", 0) for l in (entry.get("layers") or [])}
        largest = sorted(
            ({"name": m, "size": size_by_name.get(m, 0)} for m in moved),
            key=lambda d: d["size"], reverse=True,
        )[:5]
        total_bytes = sum(size_by_name.values()) or 0
        moved_bytes = sum(size_by_name.get(m, 0) for m in moved)
        models.append({
            "path": path, "layers_changed": len(moved), "layers_total": len(nmap),
            "pct": round(len(moved) / total, 4), "moved": moved[:20],
            "largest_moved": largest, "bytes_changed": moved_bytes,
            "bytes_total": total_bytes,
            "pct_bytes": round(moved_bytes / total_bytes, 4) if total_bytes else 0.0,
        })

    chunks_reused = chunks_new = chunks_reused_bytes = chunks_new_bytes = 0
    for path in new_keys:
        entry = new_tree[path]
        chs = _chunk_hashes(entry)
        if not chs:
            continue
        parent_chs = _chunk_hashes(old_tree.get(path) or {})
        new_hashes = chs - parent_chs
        reused_hashes = chs & parent_chs
        chunks_new += len(new_hashes)
        chunks_reused += len(reused_hashes)
        size_by_hash = {c["hash"]: c.get("size", 0) for c in (entry.get("chunks") or [])}
        chunks_new_bytes += sum(size_by_hash.get(h, 0) for h in new_hashes)
        chunks_reused_bytes += sum(size_by_hash.get(h, 0) for h in reused_hashes)
    chunk_total = chunks_reused + chunks_new
    dedup_efficiency = round(chunks_reused / chunk_total, 4) if chunk_total else None
    chunk_total_bytes = chunks_reused_bytes + chunks_new_bytes
    dedup_efficiency_bytes = (
        round(chunks_reused_bytes / chunk_total_bytes, 4) if chunk_total_bytes else None
    )

    def _is_dataset(path: str) -> bool:
        low = path.lower()
        return any(low.endswith(e) for e in _DATASET_EXTS) or "dataset" in low

    datasets = sorted(
        p for p in (old_keys | new_keys)
        if _is_dataset(p)
        and (old_tree.get(p) or {}).get("hash") != (new_tree.get(p) or {}).get("hash")
        and p not in added
    )

    bytes_before = sum((e or {}).get("size") or 0 for e in old_tree.values())
    bytes_after = sum((e or {}).get("size") or 0 for e in new_tree.values())

    return {
        "files": {
            "added": [{"path": p, "kind": (new_tree.get(p) or {}).get("type")} for p in added],
            "removed": [{"path": p, "kind": (old_tree.get(p) or {}).get("type")} for p in removed],
            "changed": [{"path": p, "kind": (new_tree.get(p) or {}).get("type")
                        or (old_tree.get(p) or {}).get("type")} for p in changed],
        },
        "models": models,
        "chunks": {"reused": chunks_reused, "new": chunks_new,
                   "dedup_efficiency": dedup_efficiency,
                   "status": "measured" if chunk_total else "no_chunks",
                   "reused_bytes": chunks_reused_bytes, "new_bytes": chunks_new_bytes,
                   "dedup_efficiency_bytes": dedup_efficiency_bytes},
        "datasets": datasets,
        "totals": {"bytes_before": bytes_before, "bytes_after": bytes_after},
        "summary": f"+{len(added)} -{len(removed)} ~{len(changed)} file(s)",
    }

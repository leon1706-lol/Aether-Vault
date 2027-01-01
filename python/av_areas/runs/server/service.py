"""Part of the registry server: runs."""


from sqlalchemy.ext.asyncio import AsyncSession
from av_server.models import DBRun
from typing import Optional
from sqlalchemy import select


def _run_to_dict(r: DBRun) -> dict:
    return {
        "id": r.id, "project_id": r.project_id, "name": r.name, "status": r.status,
        "kind": r.kind, "improver_id": r.improver_id,
        "parent_run_id": r.parent_run_id, "created_by": r.created_by,
        "code_pointer": r.code_pointer, "env_snapshot_id": r.env_snapshot_id,
        "avh_object_id": r.avh_object_id,
        "policy_outcome": r.policy_outcome,
        "integrity_signals": r.integrity_signals,
        "plan_id": r.plan_id, "budget_id": r.budget_id, "stop_reason": r.stop_reason,
        "metrics_summary": r.metrics_summary or {},
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


_DATASET_EXTS = {".parquet", ".csv", ".h5", ".hdf5", ".npz", ".npy", ".arrow",
                 ".jsonl", ".tfrecord", ".wav", ".flac"}


def _summarize_tree_diff(old_tree: dict, new_tree: dict) -> dict:
    """A server-OWNED semantic summary for the run-detail endpoint — deliberately NOT
    importing python/av_engine/semdiff.py (the server package has never depended on av_cli).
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


async def _fetch_run(db: AsyncSession, run_id: str) -> Optional[DBRun]:
    return (await db.execute(select(DBRun).where(DBRun.id == run_id))).scalar_one_or_none()

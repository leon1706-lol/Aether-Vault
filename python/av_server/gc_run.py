"""Garbage collection and retention: unreferenced trees and objects, old events and deliveries, and audit rows
past their plan's retention. Run by `POST /api/admin/gc` and, in the cloud, weekly by the job loop."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, tuple_, update

from av_core import pricing
from . import gc_roots, holds, own_storage
from .models import (
    DBAuditLog,
    DBCommit,
    DBEvent,
    DBObject,
    DBObjectLocation,
    DBTenant,
    DBTenantUsage,
    DBTree,
    DBWebhookDelivery,
    utcnow_naive,
)

_GC_DELETE_BATCH = 500


async def prune_audit(db, *conditions) -> int:
    """Deletes the audit rows matching `conditions`. The row that followed a deleted one keeps its hash, so the
    chain still verifies. `db` must be a bypass session: the chain runs across all workspaces."""
    ordered = select(DBAuditLog.id.label("id"), DBAuditLog.chain_hash.label("hash"),
                     func.lead(DBAuditLog.id).over(order_by=DBAuditLog.id).label("next_id")).subquery()
    doomed = select(DBAuditLog.id).where(*conditions)
    links = (await db.execute(select(ordered.c.next_id, ordered.c.hash).where(
        ordered.c.id.in_(doomed), ordered.c.next_id.is_not(None), ordered.c.next_id.not_in(doomed)))).all()
    for next_id, chain_hash in links:
        await db.execute(update(DBAuditLog).where(DBAuditLog.id == next_id).values(pruned_prev=chain_hash))
    return (await db.execute(delete(DBAuditLog).where(*conditions))).rowcount


async def apply_retention(db, *, event_days: int, audit_days: int, now: datetime | None = None) -> None:
    now = now or utcnow_naive()
    event_cutoff = now - timedelta(days=event_days)
    pairs = await holds.held_pairs(db)
    await db.execute(delete(DBEvent).where(DBEvent.ts < event_cutoff, *holds.removable_events(pairs)))

    # A workspace whose plan promises a longer audit history keeps it.
    catalog = pricing.load_catalog()
    longer: dict[int, list[str]] = {}
    for tenant_id, settings in (await db.execute(select(DBTenant.id, DBTenant.settings))).all():
        plan = ((settings or {}).get("entitlements") or {}).get("plan")
        days = (catalog["plans"].get(plan) or {}).get("audit_retention_days")
        if days and days > audit_days:
            longer.setdefault(days, []).append(tenant_id)
    special = [tenant_id for ids in longer.values() for tenant_id in ids]
    default = [DBAuditLog.ts < now - timedelta(days=audit_days)]
    if special:
        default.append(DBAuditLog.tenant_id.not_in(special))
    await prune_audit(db, *default, *holds.removable_audit(pairs))
    for days, ids in longer.items():
        await prune_audit(db, DBAuditLog.ts < now - timedelta(days=days), DBAuditLog.tenant_id.in_(ids),
                          *holds.removable_audit(pairs))


async def correct_usage(db) -> None:
    """Sets every workspace's counted bytes to what its object rows add up to."""
    away = select(DBObjectLocation.hash).where(
        DBObjectLocation.tenant_id == DBObject.tenant_id, DBObjectLocation.hash == DBObject.hash,
        DBObjectLocation.backend_id.is_not(None)).exists()  # the customer's own bucket does not count
    totals = (await db.execute(select(DBObject.tenant_id, func.coalesce(func.sum(DBObject.size), 0))
                               .where(~away).group_by(DBObject.tenant_id))).all()
    await db.execute(update(DBTenantUsage).values(bytes=0, updated_at=utcnow_naive()))
    for tenant_id, total in totals:
        await db.execute(update(DBTenantUsage).where(DBTenantUsage.tenant_id == tenant_id).values(bytes=int(total)))


async def run_gc(db, storage, cache, *, grace_seconds: int, isolation: str, event_days: int, audit_days: int) -> dict:
    """Mark and sweep, then retention. Commits; `db` must be a bypass session."""
    gc_cutoff = utcnow_naive() - timedelta(seconds=grace_seconds)

    # --- Mark phase: PER-TENANT trees/marks always -- one query shape serves both
    # isolation modes. `alive_hashes`/`visited_trees` (the union across every tenant)
    # is mathematically identical to a flat computation, since each tenant's commits
    # only ever reference trees that tenant fully wrote.
    #
    # V1.6.3: trees and commits are streamed as column tuples (`yield_per`) into
    # `gc_mark.mark_alive`, never materialized as ORM instances -- identical alive/
    # visited sets (tests/test_gc_mark.py), a fraction of the resident memory.
    from .gc_mark import TreeRow, mark_alive

    tree_stream = await db.stream(
        select(DBTree.tenant_id, DBTree.tree_hash, DBTree.child_tree_hash, DBTree.object_hash,
               DBTree.layers, DBTree.chunks, DBTree.blocks).execution_options(yield_per=2000)
    )
    tree_rows = [TreeRow(*row) async for row in tree_stream]
    commit_stream = await db.stream(
        select(DBCommit.tenant_id, DBCommit.root_tree_hash).execution_options(yield_per=2000)
    )
    roots = [(tenant_id, root) async for tenant_id, root in commit_stream]
    alive_by_tenant, visited_by_tenant, all_tree_hashes = mark_alive(tree_rows, roots)
    del tree_rows, roots
    for tenant_id, named in (await gc_roots.root_hashes(db, storage, isolation)).items():
        alive_by_tenant.setdefault(tenant_id, set()).update(named)

    alive_hashes: set = set().union(*alive_by_tenant.values()) if alive_by_tenant else set()
    visited_trees: set = set().union(*visited_by_tenant.values()) if visited_by_tenant else set()

    # --- Sweep DB objects (protect recently-created rows via grace period) ---
    # Streamed too: only the DEAD rows are ever held, and deletes go out per batch.
    obj_stream = await db.stream(
        select(DBObject.tenant_id, DBObject.hash, DBObject.created_at).execution_options(yield_per=2000)
    )
    if isolation == "isolated":
        # Tenant-scoped: a row is dead only if ITS OWN tenant's commit history no
        # longer references it. The flat union would be WRONG here -- safe under
        # isolated mode precisely because uploads/dedup never cross the tenant boundary.
        dead_pairs: set = set()
        async for t, h, created_at in obj_stream:
            if h not in alive_by_tenant.get(t, set()) and (created_at is None or created_at < gc_cutoff):
                dead_pairs.add((t, h))
        dead_pairs_list = list(dead_pairs)
        for i in range(0, len(dead_pairs_list), _GC_DELETE_BATCH):
            batch = dead_pairs_list[i : i + _GC_DELETE_BATCH]
            # One statement per batch (row-value IN), not one DELETE per pair.
            await db.execute(delete(DBObject).where(tuple_(DBObject.tenant_id, DBObject.hash).in_(batch)))
    else:
        # Shared mode (default): a hash is dead only if NO tenant's commit history
        # references it anywhere -- a per-tenant check would be wrong here, since
        # tenant B can reference an object whose one DBObject row carries tenant A's
        # id (A uploaded it first; B's identical upload was rejected as a duplicate).
        dead_hashes: set = set()
        async for _t, h, created_at in obj_stream:
            if h not in alive_hashes and (created_at is None or created_at < gc_cutoff):
                dead_hashes.add(h)
        dead_list = list(dead_hashes)
        for i in range(0, len(dead_list), _GC_DELETE_BATCH):
            batch = dead_list[i : i + _GC_DELETE_BATCH]
            await db.execute(delete(DBObject).where(DBObject.hash.in_(batch)))
    await own_storage.delete_orphans(db)

    if visited_trees:
        dead_trees = [th for th in all_tree_hashes if th not in visited_trees]
        for i in range(0, len(dead_trees), _GC_DELETE_BATCH):
            batch = dead_trees[i : i + _GC_DELETE_BATCH]
            await db.execute(delete(DBTree).where(DBTree.tree_hash.in_(batch)))

    # --- Sweep physical shard files (skip alive + recently-written, off the event loop) ---
    loop = asyncio.get_running_loop()
    # gc_cutoff is a *naive* datetime representing UTC -- calling .timestamp()
    # directly on it would make Python treat it as *local* time, silently shifting
    # the epoch by the host's UTC offset. Attaching tzinfo=utc first fixes that.
    grace_ts = gc_cutoff.replace(tzinfo=timezone.utc).timestamp()

    def purge_orphans():
        count = 0
        # Legacy flat layout (objects_dir/xx/yyyy...) -- exists in BOTH modes and is
        # always swept against the FLAT union, matching how it was originally written.
        for obj_path in storage.objects_dir.glob("*/*"):
            if obj_path.is_file():
                h = obj_path.parent.name + obj_path.name
                if h in alive_hashes:
                    continue
                if obj_path.stat().st_mtime >= grace_ts:
                    continue
                obj_path.unlink()
                count += 1
        # Tenant-scoped layout (objects_dir/<tenant_id>/xx/yyyy...) -- harmless
        # no-op if never used. `*/*/*` (3 segments) is naturally disjoint from the
        # flat layout's `*/*` glob above (2 segments), so there's no double-sweep.
        for obj_path in storage.objects_dir.glob("*/*/*"):
            if not obj_path.is_file():
                continue
            tenant_id = obj_path.parents[1].name
            h = obj_path.parent.name + obj_path.name
            if h in alive_by_tenant.get(tenant_id, set()):
                continue
            if obj_path.stat().st_mtime >= grace_ts:
                continue
            obj_path.unlink()
            count += 1
        return count

    deleted_count = await loop.run_in_executor(None, purge_orphans)

    # Rebuild the Bloom Filter(s) from the surviving set(s) -- but ONLY when the sweep
    # actually deleted something. A Redis Bloom Filter can't remove individual entries
    # (only a full reset+rebuild shrinks it), which is the ONLY reason GC ever touches
    # it at all: every upload already calls add_hash() incrementally, so an alive set
    # that didn't shrink is already correctly represented and a full rebuild would be
    # pure waste (V1.6.0, real measured cost on this project's own GC benchmark).
    # Rebuilds that DO happen batch via add_hashes() (BF.MADD, chunked) instead of one
    # BF.ADD round trip per surviving hash. Shared mode: just the global filter.
    # Isolated mode: the global filter too (legacy flat directory) plus each tenant's.
    bloom_rebuilt = deleted_count > 0
    if bloom_rebuilt:
        await cache.reset_filter()
        await cache.init_filter()
        if isolation == "isolated":
            for tenant_id, tenant_alive in alive_by_tenant.items():
                await cache.reset_filter(tenant_id)
                await cache.init_filter(tenant_id)
                await cache.add_hashes(tenant_alive, tenant_id)
        await cache.add_hashes(alive_hashes)

    await apply_retention(db, event_days=event_days, audit_days=audit_days)
    event_cutoff = utcnow_naive() - timedelta(days=event_days)
    await db.execute(
        delete(DBWebhookDelivery).where(
            DBWebhookDelivery.status.in_(["delivered", "dead"]),
            DBWebhookDelivery.updated_at < event_cutoff,
        )
    )

    await correct_usage(db)
    await db.commit()
    return {
        "status": "success",
        "alive_objects": len(alive_hashes),
        "deleted_objects": deleted_count,
        "reused_trees": len(visited_trees),
        "bloom_rebuilt": bloom_rebuilt,
    }

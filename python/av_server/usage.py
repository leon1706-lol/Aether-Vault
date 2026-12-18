"""Stored bytes per workspace and the storage quota."""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from .models import DBTenantUsage, DBUsageDaily, utcnow_naive


async def used(db, tenant_id: str) -> int:
    return (await db.execute(select(DBTenantUsage.bytes).where(DBTenantUsage.tenant_id == tenant_id))).scalar() or 0


async def reserve(db, tenant_id: str, size: int, limit: int | None) -> bool:
    """Counts `size` more bytes in the caller's transaction unless that would pass `limit`. The check and the
    increment are one statement, so parallel uploads cannot pass it together; a rollback gives the bytes back."""
    await db.execute(insert(DBTenantUsage).values(tenant_id=tenant_id, bytes=0, updated_at=utcnow_naive())
                     .on_conflict_do_nothing(index_elements=["tenant_id"]))
    statement = (update(DBTenantUsage).where(DBTenantUsage.tenant_id == tenant_id)
                 .values(bytes=DBTenantUsage.bytes + size, updated_at=utcnow_naive()).returning(DBTenantUsage.bytes))
    if limit is not None:
        statement = statement.where(DBTenantUsage.bytes + size <= limit)
    return (await db.execute(statement)).first() is not None


async def snapshot(db, day: date | None = None) -> int:
    """One `usage_daily` row per workspace and day; running it again changes nothing."""
    day = day or utcnow_naive().date()
    rows = (await db.execute(select(DBTenantUsage.tenant_id, DBTenantUsage.bytes))).all()
    for tenant_id, stored in rows:
        await db.execute(insert(DBUsageDaily).values(tenant_id=tenant_id, day=day, bytes=stored)
                         .on_conflict_do_nothing(index_elements=["tenant_id", "day"]))
    return len(rows)


async def average_gb(db, tenant_id: str, first: date, last: date, gb_bytes: int) -> int:
    """The average over the billed days, rounded down to whole gigabytes."""
    value = (await db.execute(select(func.avg(DBUsageDaily.bytes)).where(
        DBUsageDaily.tenant_id == tenant_id, DBUsageDaily.day >= first, DBUsageDaily.day <= last))).scalar()
    return int(value or 0) // gb_bytes


async def set_bytes(db, tenant_id: str, total: int) -> None:
    await db.execute(insert(DBTenantUsage).values(tenant_id=tenant_id, bytes=total, updated_at=utcnow_naive())
                     .on_conflict_do_update(index_elements=["tenant_id"],
                                            set_={"bytes": total, "updated_at": utcnow_naive()}))

"""Background jobs. One loop per server; each job claims `job_runs(name, period)`, so it runs once per period even
with several servers. `AV_JOBS=0` turns the loop off."""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from av_areas.accounts.server import trials
from av_areas.accounts.server import accounts
from . import edition, mailer, usage
from av_areas.accounts.server.billing import base as billing_base
from av_areas.accounts.server.billing import service as billing_service
from .database import system_session_factory
from .models import DBJobRun, utcnow_naive

logger = logging.getLogger(__name__)
TICK_SECONDS = 60


@dataclass(frozen=True)
class Job:
    name: str
    period: str  # minute | hour | day | week
    run: Callable[..., Awaitable[object]]  # (db, context, now); db is a bypass session, committed afterwards
    cloud_only: bool = False


def period_key(period: str, now: datetime) -> str:
    if period == "week":
        year, week, _ = now.isocalendar()
        return f"{year}-W{week:02d}"
    return now.strftime({"minute": "%Y-%m-%dT%H:%M", "hour": "%Y-%m-%dT%H", "day": "%Y-%m-%d"}[period])


async def _cold_daily(db, context, now):
    from . import own_storage

    await own_storage.cool_down(db, now)


async def _weekly_report(db, context, now):
    from . import alerts

    await alerts.weekly_report(db, now)


async def _trial_hourly(db, context, now):
    from . import alerts

    await alerts.check_storage(db, now)
    await trials.remind(db, now)
    await trials.refresh_states(db, now)


async def _usage_daily(db, context, now):
    await usage.snapshot(db, now.date())


async def _purge_daily(db, context, now):
    from . import trash

    await trash.purge_due(db, now)
    await trials.expire_cloud_data(db, context.get("objects_dir"), now)
    await trials.forget_old_devices(db, now)
    await accounts.purge_due_accounts(db, now)


async def _weekly_gc(db, context, now):
    run_gc = context.get("run_gc")
    if run_gc is not None:
        await run_gc(db)


async def _billing_hourly(db, context, now):
    from av_areas.accounts.server import price_book

    await billing_service.hourly(db, now)
    from av_areas.accounts.server.billing import programs

    await programs.hourly(db, now)
    if billing_base.mode() != "off":
        await price_book.apply_to_subscriptions(db, now)


JOBS: list[Job] = [
    Job("trials", "hour", _trial_hourly),
    Job("report", "week", _weekly_report),
    Job("usage", "day", _usage_daily),
    Job("billing", "hour", _billing_hourly),
    Job("purge", "day", _purge_daily),
    Job("cold", "day", _cold_daily),
    Job("gc", "week", _weekly_gc, cloud_only=True),
]


async def _claim(name: str, period: str) -> str | None:
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        row = (await db.execute(insert(DBJobRun).values(name=name, period=period, started_at=utcnow_naive())
                                .on_conflict_do_nothing(index_elements=["name", "period"])
                                .returning(DBJobRun.id))).scalar_one_or_none()
        await db.commit()
        return row


async def run_due(context: dict, now: datetime | None = None, jobs: list[Job] | None = None) -> list[str]:
    """Runs every job whose period has no claim yet and returns their names. A failing job is recorded and does
    not stop the others; it runs again in its next period."""
    now = now or utcnow_naive()
    ran = []
    for job in JOBS if jobs is None else jobs:
        if job.cloud_only and not edition.is_cloud():
            continue
        claim = await _claim(job.name, period_key(job.period, now))
        if claim is None:
            continue
        error = None
        try:
            async with system_session_factory() as db:
                db.info["bypass_rls"] = True
                await job.run(db, context, now)
                await db.commit()
            ran.append(job.name)
        except Exception as exc:
            logger.exception("job %s failed", job.name)
            error = type(exc).__name__
        async with system_session_factory() as db:
            db.info["bypass_rls"] = True
            await db.execute(update(DBJobRun).where(DBJobRun.id == claim).values(finished_at=utcnow_naive(), error=error))
            await db.commit()
    return ran


def enabled() -> bool:
    return os.environ.get("AV_JOBS", "1") != "0"


async def run_forever(context: dict, tick: float = TICK_SECONDS) -> None:
    while True:
        try:
            await mailer.deliver_pending()
            await run_due(context)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("job loop failed; trying again")
        await asyncio.sleep(tick)

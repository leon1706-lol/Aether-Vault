"""Part of the registry server: background."""


import asyncio
import contextlib
from .settings import AUDIT_RETENTION_DAYS, GC_GRACE_SECONDS, WEBHOOK_RETRY_INTERVAL_SECS, logger
from .store import CAS_ISOLATION, storage
from .events import EVENT_RETENTION_DAYS, process_due_webhook_deliveries
from fastapi import FastAPI
from .auth import _revocation_listener
from ..database import app_role_problem, init_db, system_session_factory
from contextlib import asynccontextmanager
from av_areas.accounts.server import price_book
from .. import audit_signing, edition, gc_run, jobs
from av_areas.accounts.server.billing import service as billing_service
from ..redis_cache import cache


async def _webhook_retry_worker(interval_secs: float = 30.0):
    """Background loop re-driving due webhook deliveries. Never raises outward — a tick
    that fails logs and retries on the next interval."""
    while True:
        await asyncio.sleep(interval_secs)
        try:
            await process_due_webhook_deliveries()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("webhook retry worker tick failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Replaces the deprecated @app.on_event("startup") hook.
    edition.check_startup()
    await init_db()
    role_problem = await app_role_problem()
    if role_problem:
        raise RuntimeError(role_problem)
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        await billing_service.assert_can_start(db)
        await price_book.refresh(db)
    await cache.init_filter()
    # Generates the server's audit-signing keypair on first boot if AV_AUDIT_SIGNING_KEY_PATH
    # is set and no key exists yet. A no-op, not a startup failure, when unset/unavailable.
    try:
        audit_signing.ensure_keypair()
    except Exception:
        logger.exception("audit signing keypair setup failed -- continuing without it")
    worker = asyncio.create_task(_webhook_retry_worker(WEBHOOK_RETRY_INTERVAL_SECS))
    listener = asyncio.create_task(_revocation_listener())
    tasks = [worker, listener, asyncio.create_task(price_book.keep_fresh())]
    if jobs.enabled():
        tasks.append(asyncio.create_task(jobs.run_forever({"objects_dir": storage.objects_dir, "run_gc": _scheduled_gc})))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _scheduled_gc(db) -> dict:
    return await gc_run.run_gc(db, storage, cache, grace_seconds=GC_GRACE_SECONDS, isolation=CAS_ISOLATION,
                               event_days=EVENT_RETENTION_DAYS, audit_days=AUDIT_RETENTION_DAYS)

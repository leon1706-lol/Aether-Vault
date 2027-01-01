"""Part of the registry server: system."""


import json
import os
from typing import Any, Dict
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import DBWebhookDelivery
from fastapi import Depends, Response
from ..services.settings import _installed_version
from av_areas.integrations.server.routes import migration as migration_routes
from av_core import pricing
from .. import access, metrics
from ..redis_cache import cache
from sqlalchemy import func, select
from ..database import get_session
from ..services import idle
from av_core import codec as objcodec
from ..services.auth import require_scope
from ..services.store import storage
from fastapi import APIRouter


router = APIRouter()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get("/api/pricing")
async def get_pricing() -> Dict[str, Any]:
    """The public price list, net of VAT, in cents."""
    catalog = pricing.load_catalog()
    return {**catalog, "plans": {name: {**plan, "all_features": pricing.features_of(name, catalog)}
                                 for name, plan in catalog["plans"].items()}}


@router.get("/api/health")
def health_check() -> dict:
    """Liveness: DB-free, auth-exempt, always answers if the process is up at all. Do
    NOT add any dependency check here — VaultClient.server_available() and every CI
    probe key off this staying reachable even when the server is otherwise unhealthy
    (e.g. an unwritable AV_DATA_DIR — see /api/ready for that check)."""
    return {"status": "ok", "version": _installed_version(), "object_encodings": [objcodec.ENCODING],
            "others_idle_seconds": idle.others_idle_seconds(),
            "driver": {"range_reads": True, "batch_download": True, "workload_tokens": True, "driver_policy": True, "fabric": True}}


@router.get("/api/ready")
async def readiness_check(db: AsyncSession = Depends(get_session)) -> Response:
    """Readiness — DB connectivity, Redis reachability, and AV_DATA_DIR writability.
    Targets the failure mode where /api/health stays green even when AV_DATA_DIR is
    unwritable and every object upload 500s. 200 with `ready: true` when every check
    passes; 503 with per-check detail otherwise -- never raises."""
    checks: dict[str, bool] = {}

    try:
        await db.execute(select(1))
        checks["database"] = True
    except Exception:
        checks["database"] = False

    try:
        # cache.ping() is a raw connectivity probe that does not swallow errors, unlike
        # check_hash_exists() which deliberately fails OPEN for its own optimistic use.
        await cache.ping()
        checks["redis"] = True
    except Exception:
        checks["redis"] = False

    try:
        probe = storage.base_path / f".ready-probe-{os.getpid()}"
        probe.write_text("ok")
        probe.unlink()
        checks["data_dir_writable"] = True
    except Exception:
        checks["data_dir_writable"] = False

    ready = all(checks.values())
    body = json.dumps({"ready": ready, "checks": checks})
    return Response(content=body, media_type="application/json",
                    status_code=200 if ready else 503)


@router.get("/api/metrics", dependencies=[Depends(require_scope("admin")),
    Depends(access.require_platform("developer"))])
async def get_metrics(db: AsyncSession = Depends(get_session)) -> Response:
    """Prometheus text-exposition metrics. `admin`-scoped like every other observability
    surface in this file. Per-process counters ONLY -- webhook queue depth and DB pool
    state are live snapshots at scrape time, everything else is a running total."""
    from ..database import app_engine, engine

    try:
        queue_depth = (await db.execute(
            select(func.count()).select_from(DBWebhookDelivery)
            .where(DBWebhookDelivery.status.in_(["pending", "failed"]))
        )).scalar_one()
    except Exception:
        queue_depth = None

    pool_stats = {}
    for name, target_engine in (("primary", engine), ("app", app_engine)):
        if name == "app" and target_engine is engine:
            continue  # AV_APP_DATABASE_URL unset -- don't double-report the same engine
        try:
            pool_stats[name] = {"checked_out": target_engine.pool.checkedout()}
        except Exception:
            pass

    from .. import sysres as _sysres

    try:
        migration = await migration_routes.stats(db)
    except Exception:
        migration = None

    body = metrics.render_prometheus_text(
        webhook_queue_depth=queue_depth, db_pool_stats=pool_stats,
        process_rss_bytes=_sysres.current_rss_bytes(), process_peak_rss_bytes=_sysres.peak_rss_bytes(),
        migration=migration,
    )
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")

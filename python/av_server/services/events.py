"""Part of the registry server: events."""


import asyncio
import hashlib
import hmac as hmac_mod
import os
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import DBCommit, DBEvent, DBWebhook, DBWebhookDelivery, utcnow_naive
from .settings import WEBHOOK_DISABLE_AFTER, WEBHOOK_MAX_ATTEMPTS, WEBHOOK_RETRY_INTERVAL_SECS, WEBHOOK_RETRY_MAX_SECS, logger
from ..audit import request_audit as _audit
from .trees import _resolve_tree_cached
from av_areas.runs.server.service import _summarize_tree_diff
from .. import alerts, edition, netguard, rate_limit
from ..database import async_session_factory, system_session_factory
from ..redis_cache import cache
from ..sso_crypto import decrypt_value
from sqlalchemy import func, select
from datetime import timedelta


EVENT_RETENTION_DAYS = int(os.environ.get("AV_EVENT_RETENTION_DAYS", "30"))
_WEBHOOK_TIMEOUT_SECS = 10

# --- RSI R6: server-side anomaly detectors ------------
#
# Each detector emits its own `kind="anomaly"` event (payload carries a `"type"`
# discriminator) ALONGSIDE whatever event the mutation already emits -- a dedicated,
# low-noise feed a monitoring webhook can subscribe to by kind alone. No new delivery
# path: anomalies ride the exact same `_emit_event()` mechanism as `commit`/`run` events.
AV_ANOMALY_METRIC_JUMP_RATIO = float(os.environ.get("AV_ANOMALY_METRIC_JUMP_RATIO", "3.0"))
AV_ANOMALY_MASS_REWRITE_FILES = int(os.environ.get("AV_ANOMALY_MASS_REWRITE_FILES", "200"))
AV_ANOMALY_AUTH_SPIKE_THRESHOLD = int(os.environ.get("AV_ANOMALY_AUTH_SPIKE_THRESHOLD", "5"))
AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS = float(os.environ.get("AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS", "60"))

# In-process sliding window of recent auth failures, keyed by client identifier.
# Intentionally NOT Redis-backed by default: a single-process best-effort signal, not a
# durable security record -- the audit log is already that. Resets after tripping so one
# burst raises exactly one anomaly, not one per subsequent failure.
_AUTH_FAILURE_WINDOW: dict[str, list[float]] = {}
# V1.6.3: the window used to keep an entry for every client identifier that ever failed
# (a host that fails fewer than threshold times leaves its list behind forever, and a
# token-spraying client can mint unbounded keys). Stale keys are pruned every
# _AUTH_FAILURE_PRUNE_EVERY calls and the map is hard-capped.
_AUTH_FAILURE_PRUNE_EVERY = 256
_AUTH_FAILURE_MAX_KEYS = int(os.environ.get("AV_AUTH_SPIKE_MAX_KEYS", "4096"))
_auth_failure_calls = 0


def _prune_auth_failure_window(now: float) -> None:
    stale = [k for k, ts in _AUTH_FAILURE_WINDOW.items()
             if not ts or now - ts[-1] >= AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS]
    for k in stale:
        _AUTH_FAILURE_WINDOW.pop(k, None)
    overflow = len(_AUTH_FAILURE_WINDOW) - _AUTH_FAILURE_MAX_KEYS
    if overflow > 0:
        # Drop the keys whose newest failure is oldest -- the least likely to still burst.
        for k, _ in sorted(_AUTH_FAILURE_WINDOW.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[:overflow]:
            _AUTH_FAILURE_WINDOW.pop(k, None)


# AV_AUTH_SPIKE_BACKEND=redis makes the burst count accurate across N replicas, reusing
# the same Lua INCR+EXPIRE primitive and fail-open posture as the rate limiter.
_AUTH_SPIKE_BACKEND = os.environ.get("AV_AUTH_SPIKE_BACKEND", "memory")


async def _note_auth_failure(key: str) -> bool:
    """Records one auth failure for `key`; returns True the moment this failure pushes
    the recent count (within the window) over the threshold -- the caller emits an
    anomaly exactly then, and only then. One async call shape for both backends is
    simpler than a sync/async split."""
    if _AUTH_SPIKE_BACKEND == "redis":
        try:
            redis_key = f"av:authfail:{key}"
            count = await cache._client.eval(
                rate_limit._INCR_AND_EXPIRE_LUA, 1, redis_key,
                int(AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS),
            )
        except Exception:
            return False  # fail open — a missed anomaly beats a 500 on every login
        if count >= AV_ANOMALY_AUTH_SPIKE_THRESHOLD:
            try:
                await cache._client.delete(redis_key)  # mirrors window.clear() below
            except Exception:
                pass
            return True
        return False

    import time as _time

    global _auth_failure_calls
    now = _time.monotonic()
    _auth_failure_calls += 1
    if _auth_failure_calls % _AUTH_FAILURE_PRUNE_EVERY == 0 or len(_AUTH_FAILURE_WINDOW) > _AUTH_FAILURE_MAX_KEYS:
        _prune_auth_failure_window(now)
    window = _AUTH_FAILURE_WINDOW.setdefault(key, [])
    window[:] = [t for t in window if now - t < AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS]
    window.append(now)
    if len(window) >= AV_ANOMALY_AUTH_SPIKE_THRESHOLD:
        _AUTH_FAILURE_WINDOW.pop(key, None)  # one burst -> exactly one anomaly; no residue
        return True
    return False


async def _emit_auth_spike_anomaly(identifier: str, reason: str) -> None:
    """Called from `require_token`'s 401 branch (no `db` dependency injected) -- opens
    its own short-lived session, fire-and-forget, so a burst of bad tokens never adds
    latency to the 401 response itself."""
    try:
        async with async_session_factory() as session:
            await _emit_event(session, None, "anomaly", {
                "type": "auth_spike", "identifier": identifier, "reason": reason,
                "threshold": AV_ANOMALY_AUTH_SPIKE_THRESHOLD,
                "window_secs": AV_ANOMALY_AUTH_SPIKE_WINDOW_SECS,
            })
            await session.commit()
    except Exception:  # pragma: no cover — must never surface to the caller
        logger.exception("auth-spike anomaly emission failed")


def _detect_metric_jump(old_metrics: dict | None, new_metrics: dict | None) -> list[dict]:
    """Flags any metric present in both commits whose magnitude changed by more than
    `AV_ANOMALY_METRIC_JUMP_RATIO`x -- a coarse proxy, not a statistical outlier model.
    `old` == 0 is treated as "any nonzero new value is a jump" rather than dividing by zero."""
    old_metrics, new_metrics = old_metrics or {}, new_metrics or {}
    jumps = []
    for key, new_val in new_metrics.items():
        old_val = old_metrics.get(key)
        if not isinstance(new_val, (int, float)) or not isinstance(old_val, (int, float)):
            continue
        if old_val == 0:
            if new_val != 0:
                jumps.append({"metric": key, "old": old_val, "new": new_val, "ratio": None})
            continue
        ratio = abs(new_val - old_val) / abs(old_val)
        if ratio >= AV_ANOMALY_METRIC_JUMP_RATIO:
            jumps.append({"metric": key, "old": old_val, "new": new_val, "ratio": ratio})
    return jumps


async def _detect_commit_anomalies(db: AsyncSession, project_id: str, commit_hash: str,
                                   metrics: dict, parent_hash: str | None,
                                   new_tree_hash: str | None) -> None:
    """Best-effort: metric-jump and mass-rewrite detection against the parent commit.
    Never raises — a detector failing must never fail the commit it's inspecting."""
    if not parent_hash:
        return
    try:
        parent = (await db.execute(
            select(DBCommit).where(DBCommit.hash == parent_hash)
        )).scalar_one_or_none()
        if parent is None:
            return
        for jump in _detect_metric_jump(parent.metrics, metrics):
            await _emit_event(db, project_id, "anomaly", {
                "type": "metric_jump", "commit_hash": commit_hash,
                "parent_hash": parent_hash, **jump,
            })
        if parent.root_tree_hash and new_tree_hash:
            old_tree = await _resolve_tree_cached(db, parent.root_tree_hash)
            new_tree = await _resolve_tree_cached(db, new_tree_hash)
            diff = _summarize_tree_diff(old_tree, new_tree)
            # _summarize_tree_diff() nests these three lists under "files", not top-level.
            diff_files = diff.get("files") or {}
            changed_count = (len(diff_files.get("added") or []) + len(diff_files.get("removed") or [])
                            + len(diff_files.get("changed") or []))
            if changed_count >= AV_ANOMALY_MASS_REWRITE_FILES:
                await _emit_event(db, project_id, "anomaly", {
                    "type": "mass_rewrite", "commit_hash": commit_hash,
                    "parent_hash": parent_hash, "changed_files": changed_count,
                })
    except Exception:  # pragma: no cover — a detector bug must never break a push
        logger.exception("anomaly detection failed for commit %s", commit_hash)


async def _emit_event(db: AsyncSession, project_id: str | None, kind: str, payload: dict | None):
    """Appends one event row (flushed so the cursor id exists) and schedules signed
    webhook deliveries as a background task — never blocking or failing the mutation.
    With zero active webhooks no task is created at all: fire-and-forget tasks that
    open their own sessions must never become routine overhead (they leak connections
    across TestClient requests otherwise)."""
    row = DBEvent(project_id=project_id, kind=kind, payload=payload)
    db.add(row)
    await db.flush()
    await alerts.on_event(db, row)
    hook_count = (
        await db.execute(
            select(func.count()).select_from(DBWebhook).where(DBWebhook.active.is_(True))
        )
    ).scalar_one()
    if not hook_count:
        return row.id

    async def _deliver_later():
        try:
            async with async_session_factory() as session:
                hooks = (
                    await session.execute(select(DBWebhook).where(DBWebhook.active.is_(True)))
                ).scalars().all()
                await _deliver_webhooks(session, hooks,
                    {"id": row.id, "kind": kind, "project_id": project_id, "payload": payload})
                await session.commit()
        except Exception:  # pragma: no cover — delivery must never break the mutation
            logger.exception("webhook delivery scheduling failed")

    asyncio.create_task(_deliver_later())
    return row.id


def _sign(secret: str, body: bytes) -> str:
    return hmac_mod.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _event_body(event: dict) -> bytes:
    """The canonical signed body for an event dict {id, kind, project_id, payload}.

    Shared by first-attempt delivery AND retries so a retry reconstructs the
    byte-identical (and therefore signature-identical) payload."""
    import json as _json

    if event["kind"] == "alert":  # Slack and Teams incoming webhooks take exactly this
        return _json.dumps({"text": (event.get("payload") or {}).get("text", "")}).encode()

    return _json.dumps(
        {"id": event["id"], "kind": event["kind"], "project_id": event.get("project_id"), "payload": event.get("payload")},
        sort_keys=True,
    ).encode()


async def _deliver_one(hook, delivery: DBWebhookDelivery, event: dict,
                       db: AsyncSession | None = None) -> None:
    """One POST attempt for one hook, persisting the outcome onto its delivery row.

    Failure handling: attempt++ with next_retry_at scheduled at the retry interval;
    exhausting AV_WEBHOOK_MAX_ATTEMPTS dead-letters the row (status='dead'). The row is
    created 'pending' BEFORE the POST so a crash mid-delivery still leaves a retryable
    record rather than a silently dropped fan-out."""
    body = _event_body(event)
    headers = {
        "Content-Type": "application/json",
        "X-AV-Event-Id": str(event["id"]),
        "X-AV-Event-Kind": event["kind"],
        "X-AV-Signature": _sign(decrypt_value(hook.secret), body),
    }
    loop = asyncio.get_running_loop()

    def _post():
        import requests as _requests

        try:
            if edition.block_private_urls():
                resp = netguard.send("POST", hook.url, content=body, headers=headers, timeout=_WEBHOOK_TIMEOUT_SECS)
            else:
                resp = _requests.post(hook.url, data=body, headers=headers,
                                      timeout=_WEBHOOK_TIMEOUT_SECS)
            return resp.status_code, None
        except Exception as exc:
            return None, str(exc)

    status_code, error = await loop.run_in_executor(None, _post)
    now = utcnow_naive()
    if status_code is not None and 200 <= status_code < 300:
        delivery.status = "delivered"
        delivery.response_code = status_code
        delivery.last_error = None
        delivery.next_retry_at = None
        # A success clears the failure streak -- healthy again, not "N away from disabled".
        hook.last_success_at = now
        hook.consecutive_failures = 0
    else:
        delivery.attempt += 1
        delivery.response_code = status_code
        delivery.last_error = error or f"http_{status_code}"
        hook.last_failure_at = now
        hook.consecutive_failures = (hook.consecutive_failures or 0) + 1
        if delivery.attempt >= WEBHOOK_MAX_ATTEMPTS:
            delivery.status = "dead"
            logger.warning("webhook %s dead-lettered after %s attempts", hook.url,
                           delivery.attempt)
        else:
            delivery.status = "failed"
            # Exponential backoff: attempt 1->interval, 2->2x, 3->4x, ... capped at
            # WEBHOOK_RETRY_MAX_SECS so a chronically-broken endpoint doesn't hammer itself.
            backoff = min(WEBHOOK_RETRY_INTERVAL_SECS * (2 ** (delivery.attempt - 1)),
                          WEBHOOK_RETRY_MAX_SECS)
            delivery.next_retry_at = now + timedelta(seconds=backoff)
        # 0 (default) = never auto-disable. Only ever transitions active -> disabled,
        # never touches a webhook a human already turned off.
        if (WEBHOOK_DISABLE_AFTER > 0 and hook.active
                and hook.consecutive_failures >= WEBHOOK_DISABLE_AFTER):
            hook.active = False
            hook.disabled_reason = (
                f"auto-disabled after {hook.consecutive_failures} consecutive failed "
                f"deliveries (last: {delivery.last_error})"
            )
            logger.warning("webhook %s auto-disabled after %s consecutive failures",
                           hook.url, hook.consecutive_failures)
            if db is not None:
                await _emit_event(db, hook.project_id, "webhook_disabled", {
                    "webhook_id": hook.id, "url": hook.url,
                    "consecutive_failures": hook.consecutive_failures,
                })
                # System-triggered -- username None reads as "not a human action".
                _audit(db, None, "webhook.auto_disable", hook.project_id, {
                    "webhook_id": hook.id, "consecutive_failures": hook.consecutive_failures,
                }, status_code=200)


async def process_due_webhook_deliveries() -> int:
    """Re-drives every due pending/failed delivery (called by the interval worker and
    exposed to tests). Returns how many rows were re-attempted. Uses
    `system_session_factory` (bypass-RLS), since this worker is legitimately
    cross-tenant -- every tenant's due deliveries must be re-driven.

    `.with_for_update(skip_locked=True)` is what makes this safe under N replicas:
    without it, every replica's interval timer would independently re-deliver the SAME
    due rows. SKIP LOCKED makes this a claim-a-batch queue-consumer pattern instead --
    N replicas processing DIFFERENT due rows in parallel. Degrades to today's
    single-replica behavior at N=1.

    Deliberately the MINIMAL fix: holds the row lock across all 100 deliveries in this
    batch rather than releasing it before the outbound HTTP calls -- SKIP LOCKED alone
    already closes the duplication bug, which is the correctness-critical half.
    """
    now = utcnow_naive()
    delivered = 0
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        rows = (await db.execute(
            select(DBWebhookDelivery)
            .where(DBWebhookDelivery.status.in_(["pending", "failed"]))
            .where((DBWebhookDelivery.next_retry_at.is_(None))
                   | (DBWebhookDelivery.next_retry_at <= now))
            .limit(100)
            .with_for_update(skip_locked=True)
        )).scalars().all()
        for delivery in rows:
            hook = (await db.execute(
                select(DBWebhook).where(DBWebhook.id == delivery.webhook_id)
            )).scalar_one_or_none()
            # Hook deleted since scheduling → dead-letter the orphan instead of looping.
            if hook is None:
                delivery.status = "dead"
                delivery.last_error = "webhook deleted"
                continue
            if not hook.active:
                delivery.status = "dead"
                delivery.last_error = "webhook deactivated"
                continue
            event = {"id": delivery.event_id or -1, "kind": delivery.event_kind,
                     "project_id": delivery.project_id, "payload": delivery.payload}
            await _deliver_one(hook, delivery, event, db)
            delivered += 1
        await db.commit()
    return delivered


async def _deliver_webhooks(db: AsyncSession, hooks: list, event: dict) -> None:
    """POSTs the event to every matching active webhook, signed, in worker threads.
    Every attempt is persisted in webhook_deliveries BEFORE the request goes out and
    updated after; delivery rows ride the MUTATION's own transaction, so a rolled-back
    mutation never leaves phantom delivery records."""
    matching = [
        h for h in hooks
        if (h.project_id is None or h.project_id == event.get("project_id"))
        and (h.kinds is None or event["kind"] in h.kinds)
    ]
    if not matching:
        return

    for hook in matching:
        delivery = DBWebhookDelivery(
            webhook_id=hook.id, event_id=event["id"] if event["id"] >= 0 else None,
            event_kind=event["kind"], project_id=event.get("project_id"),
            payload=event.get("payload"), attempt=1, status="pending",
            next_retry_at=None,
        )
        db.add(delivery)
        await db.flush()
        await _deliver_one(hook, delivery, event, db)

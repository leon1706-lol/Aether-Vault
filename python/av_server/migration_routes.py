"""Organisation migration (AV Main): connections, batches and jobs that workers take by lease. The registry keeps the
plan, the approval and the outcome; the migration itself runs on the worker with the same engine as `av migrate`.

A connection's secret is write-only here: it leaves the registry only to the worker that holds a job's lease."""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import timedelta
from fnmatch import fnmatchcase

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import func, select

from . import alerts, audit_signing, authz, migration_policy, migration_rules, org_rules
from .database import get_session
from .models import (DBMigrationBatch, DBMigrationCertificate, DBMigrationConnection, DBMigrationEvent, DBMigrationIdentity, DBMigrationJob,
                     DBRole, DBRoleBinding, DBUser, utcnow_naive)
from .sso_crypto import decrypt_value, encrypt_value
from .audit import audit as _audit
from .callers import caller as _caller
from .workload import _need, _NAME

router = APIRouter()

SCOPE = "migration:write"
LEASE_SECONDS = 300
MAX_ATTEMPTS = 5
OVERDUE_SECONDS = 3600
CONNECTION_LIMITS = {"max_parallel": 64, "workers": 32, "max_rate": 10**12, "requests_per_second": 10_000}
# What other systems call their access levels; a word not listed counts as the smallest right that can read.
_LEVELS = {0: ("none", "no_permissions", "no_access"),
           1: ("read", "reader", "viewer", "guest", "reporter", "triage", "pull"),
           2: ("write", "contributor", "developer", "edit", "editor", "member", "push"),
           3: ("maintain", "maintainer"), 4: ("admin", "manage", "owner")}
LEVELS = {word: level for level, words in _LEVELS.items() for word in words}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_LIMIT = 1_000_000  # bytes of a plan, progress or report


def _allowed(request: Request, scope: str = SCOPE) -> tuple[str, str]:
    _, tenant_id, who = _caller(request)
    if not authz.has_scope(getattr(request.state, "scopes", None), scope):
        raise HTTPException(status_code=403, detail=f"scope_denied: {scope} is required")
    return tenant_id, who


def _document(body: dict, key: str) -> dict:
    value = body.get(key) or {}
    if not isinstance(value, dict) or len(json.dumps(value)) > _LIMIT:
        raise HTTPException(status_code=422, detail=f"{key} must be an object of at most {_LIMIT} bytes")
    return value


def _number(body: dict, key: str, lowest: int, highest: int, default: int | None = None) -> int | None:
    value = body.get(key, default)
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not lowest <= value <= highest):
        raise HTTPException(status_code=422, detail=f"{key} must be a whole number from {lowest} to {highest}")
    return value


def plan_hash(source: str, target: str, connection: str | None, plan: dict) -> str:
    """Everything an approval is for: a change to any of it needs a new one."""
    text = json.dumps([source, target, connection, plan], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _job_audit(db, job: DBMigrationJob, who: str, kind: str, detail: dict | None = None) -> None:
    db.add(DBMigrationEvent(tenant_id=job.tenant_id, job_id=job.id, ts=utcnow_naive(), kind=kind, who=who, detail=detail))
    _audit(db, who, f"migration.{kind}", job.tenant_id, {"job": job.id, **(detail or {})})


def _job_out(job: DBMigrationJob) -> dict:
    return {"id": job.id, "batch": job.batch_id, "source": job.source, "connection": job.connection,
            "target_project": job.target_project, "owner": job.owner, "state": job.state, "plan": job.plan,
            "plan_hash": job.plan_hash, "approved": migration_rules.approval_holds(job.approved_hash, job.plan_hash),
            "approved_by": job.approved_by, "requested_by": job.requested_by, "attempts": job.attempts,
            "worker": job.lease_worker, "repeat_minutes": job.repeat_minutes, "progress": job.progress,
            "report": {k: v for k, v in job.report.items() if k != "digests"} if isinstance(job.report, dict) else job.report}


async def _refusals(db, job: DBMigrationJob) -> tuple[list[str], dict]:
    """The company rules' objections to `job`, and the migration block they came from."""
    block = ((await org_rules.of(db, job.tenant_id)) or {}).get("migration") or {}
    region = None
    if job.connection:
        row = await db.get(DBMigrationConnection, (job.tenant_id, job.connection))
        region = (row.options or {}).get("region") if row is not None else None
    return migration_policy.refusals(block, job.source, job.target_project, job.plan, region,
                                     os.environ.get("AV_REGION")), block


def _sensitive(block: dict, job: DBMigrationJob) -> bool:
    return any(fnmatchcase(job.target_project, pattern) for pattern in block.get("sensitive", []))


def _two_people(block: dict, job: DBMigrationJob) -> bool:
    return (os.environ.get("AV_MIGRATION_FOUR_EYES") == "1" or block.get("require_approval", False)
            or _sensitive(block, job))


def _count(value) -> int:
    """How many a report names: a list's length or a whole number."""
    if isinstance(value, list):
        return len(value)
    return value if type(value) is int and value > 0 else 0


async def stats(db) -> dict:
    """Numbers for `/api/metrics`: jobs per state, live workers, how long the oldest approved job has waited."""
    now = utcnow_naive()
    states = dict((await db.execute(select(DBMigrationJob.state, func.count()).group_by(DBMigrationJob.state))).all())
    workers = (await db.execute(select(func.count(func.distinct(DBMigrationJob.lease_worker)))
                                .where(DBMigrationJob.lease_until > now))).scalar_one()
    oldest = (await db.execute(select(func.min(DBMigrationJob.created_at))
                               .where(DBMigrationJob.state == "approved"))).scalar_one()
    conflicts = (await db.execute(select(func.count()).select_from(DBMigrationEvent)
                                  .where(DBMigrationEvent.kind == "sync.conflict"))).scalar_one()
    return {"jobs": states, "workers": workers, "conflicts": conflicts,
            "waiting_seconds": int((now - oldest).total_seconds()) if oldest else 0}


async def _job(db, tenant_id: str, job_id: str) -> DBMigrationJob:
    row = (await db.execute(select(DBMigrationJob).where(DBMigrationJob.id == job_id,
                                                         DBMigrationJob.tenant_id == tenant_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such migration job")
    return row


@router.post("/api/migration/connections", status_code=201)
async def add_connection(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _allowed(request)
    name, kind = _need(body, "name", _NAME), _need(body, "kind", _NAME)
    if await db.get(DBMigrationConnection, (tenant_id, name)) is not None:
        raise HTTPException(status_code=409, detail=f"a connection named '{name}' exists")
    secret = body.get("secret")
    if secret is not None and not isinstance(secret, str):
        raise HTTPException(status_code=422, detail="secret must be text")
    options = _document(body, "options")
    for key, most in CONNECTION_LIMITS.items():
        if key in options:
            options[key] = _number(options, key, 1, most, 1)
    db.add(DBMigrationConnection(tenant_id=tenant_id, name=name, kind=kind, url=str(body.get("url") or "")[:500],
                                 options=options, secret=encrypt_value(secret) if secret else None,
                                 created_by=who))
    _audit(db, who, "migration.connection.add", tenant_id, {"name": name, "kind": kind})
    await db.commit()
    return {"name": name, "kind": kind}


@router.get("/api/migration/connections")
async def connections(request: Request, db=Depends(get_session)):
    tenant_id, _ = _allowed(request)
    rows = (await db.execute(select(DBMigrationConnection).where(DBMigrationConnection.tenant_id == tenant_id)
                             .order_by(DBMigrationConnection.name))).scalars().all()
    return [{"name": r.name, "kind": r.kind, "url": r.url, "options": r.options, "has_secret": bool(r.secret),
             "created_by": r.created_by} for r in rows]


@router.delete("/api/migration/connections/{name}")
async def remove_connection(name: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _allowed(request)
    row = await db.get(DBMigrationConnection, (tenant_id, name))
    if row is None:
        raise HTTPException(status_code=404, detail=f"no connection is named '{name}'")
    await db.delete(row)
    _audit(db, who, "migration.connection.remove", tenant_id, {"name": name})
    await db.commit()
    return {"removed": name}


def _window(body: dict) -> list[int | None]:
    window: list[int | None] = []
    for key in ("window_start", "window_end"):
        value = body.get(key)
        if value is not None and not (isinstance(value, str) and _TIME.match(value)):
            raise HTTPException(status_code=422, detail=f"{key} is a time of day, HH:MM in UTC")
        window.append(None if value is None else int(value[:2]) * 60 + int(value[3:]))
    if (window[0] is None) != (window[1] is None) or (window[0] is not None and window[0] == window[1]):
        raise HTTPException(status_code=422, detail="a window needs two different times")
    return window


@router.post("/api/migration/batches", status_code=201)
async def add_batch(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _allowed(request)
    window = _window(body)
    batch = DBMigrationBatch(id=f"batch-{uuid.uuid4().hex[:12]}", tenant_id=tenant_id, name=_need(body, "name"),
                             window_start=window[0], window_end=window[1],
                             max_parallel=_number(body, "max_parallel", 1, 64, 2), created_by=who, created_at=utcnow_naive())
    db.add(batch)
    _audit(db, who, "migration.batch.create", tenant_id, {"batch": batch.id})
    await db.commit()
    return {"id": batch.id}


async def _batch(db, tenant_id: str, batch_id: str) -> DBMigrationBatch:
    row = (await db.execute(select(DBMigrationBatch).where(DBMigrationBatch.id == batch_id,
                                                           DBMigrationBatch.tenant_id == tenant_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no such batch")
    return row


@router.post("/api/migration/batches/{batch_id}/schedule")
async def schedule_batch(batch_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    """When the batch's jobs may run (no window: always) and how many at once."""
    tenant_id, who = _allowed(request)
    batch = await _batch(db, tenant_id, batch_id)
    batch.window_start, batch.window_end = _window(body)
    batch.max_parallel = _number(body, "max_parallel", 1, 64, batch.max_parallel)
    _audit(db, who, "migration.batch.schedule", tenant_id, {"batch": batch.id, "window": [body.get("window_start"),
                                                                                        body.get("window_end")]})
    await db.commit()
    return {"id": batch.id}


def _clock(minutes: int | None) -> str | None:
    return None if minutes is None else f"{minutes // 60:02d}:{minutes % 60:02d}"


@router.get("/api/migration/batches")
async def batches(request: Request, db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    rows = (await db.execute(select(DBMigrationBatch).where(DBMigrationBatch.tenant_id == tenant_id)
                             .order_by(DBMigrationBatch.created_at))).scalars().all()
    counts = (await db.execute(select(DBMigrationJob.batch_id, DBMigrationJob.state, func.count())
                               .where(DBMigrationJob.tenant_id == tenant_id)
                               .group_by(DBMigrationJob.batch_id, DBMigrationJob.state))).all()
    return [{"id": r.id, "name": r.name, "window_start": _clock(r.window_start), "window_end": _clock(r.window_end),
             "max_parallel": r.max_parallel, "jobs": {state: n for batch, state, n in counts if batch == r.id}}
            for r in rows]


@router.post("/api/migration/jobs", status_code=201)
async def add_job(request: Request, body: dict = Body(...), db=Depends(get_session)):
    tenant_id, who = _allowed(request)
    batch = await _batch(db, tenant_id, _need(body, "batch"))
    source, target = _need(body, "source"), _need(body, "target_project", _NAME)
    connection = body.get("connection")
    if connection is not None and await db.get(DBMigrationConnection, (tenant_id, str(connection))) is None:
        raise HTTPException(status_code=422, detail=f"no connection is named '{connection}'")
    plan = _document(body, "plan")
    job = DBMigrationJob(id=f"job-{uuid.uuid4().hex[:12]}", tenant_id=tenant_id, batch_id=batch.id, source=source,
                         connection=connection, target_project=target, owner=str(body.get("owner") or who)[:200],
                         state="awaiting_approval", plan=plan, plan_hash=plan_hash(source, target, connection, plan),
                         requested_by=who, attempts=0, repeat_minutes=_number(body, "repeat_minutes", 5, 10080),
                         created_at=utcnow_naive())
    db.add(job)
    await db.flush()
    _job_audit(db, job, who, "job.create", {"source": source, "target": target})
    await db.commit()
    await alerts.notify(db, tenant_id, target, "migration_approval",
                        f"A migration of {source} into {target} waits for approval (job {job.id}).")
    return _job_out(job)


@router.get("/api/migration/jobs")
async def jobs(request: Request, batch: str | None = None, state: str | None = None, db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    query = select(DBMigrationJob).where(DBMigrationJob.tenant_id == tenant_id).order_by(DBMigrationJob.created_at)
    if batch:
        query = query.where(DBMigrationJob.batch_id == batch)
    if state:
        query = query.where(DBMigrationJob.state == state)
    return [_job_out(j) for j in (await db.execute(query)).scalars().all()]


@router.get("/api/migration/jobs/{job_id}")
async def show_job(job_id: str, request: Request, db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    job = await _job(db, tenant_id, job_id)
    events = (await db.execute(select(DBMigrationEvent).where(DBMigrationEvent.job_id == job.id,
                                                              DBMigrationEvent.tenant_id == tenant_id)
                               .order_by(DBMigrationEvent.id))).scalars().all()
    return {**_job_out(job), "events": [{"ts": e.ts.isoformat(), "kind": e.kind, "who": e.who, "detail": e.detail}
                                        for e in events]}


@router.post("/api/migration/jobs/{job_id}/change")
async def change_job(job_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    """A new plan or owner. A changed plan loses its approval."""
    tenant_id, who = _allowed(request)
    job = await _job(db, tenant_id, job_id)
    if job.state == "running":
        raise HTTPException(status_code=409, detail="a running job cannot be changed")
    if "owner" in body:
        job.owner = _need(body, "owner")
    if "plan" in body:
        job.plan, job.changed_by = _document(body, "plan"), who
        job.plan_hash = plan_hash(job.source, job.target_project, job.connection, job.plan)
        if not migration_rules.approval_holds(job.approved_hash, job.plan_hash):
            job.state, job.approved_by = "awaiting_approval", None
    _job_audit(db, job, who, "job.change", {"plan_hash": job.plan_hash, "owner": job.owner})
    await db.commit()
    return _job_out(job)


@router.post("/api/migration/jobs/{job_id}/approve")
async def approve(job_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    """`plan_hash` is the plan the approver saw."""
    tenant_id, who = _allowed(request, "review")
    job = await _job(db, tenant_id, job_id)
    if job.state != "awaiting_approval":
        raise HTTPException(status_code=409, detail=f"a {job.state} job does not wait for approval")
    found, block = await _refusals(db, job)
    if found:
        _job_audit(db, job, who, "job.refused", {"reasons": found})
        await db.commit()
        raise HTTPException(status_code=403, detail={"error": "policy_denied", "reason": "; ".join(found)})
    if _sensitive(block, job) and who not in block.get("approvers", []):
        raise HTTPException(status_code=403, detail="policy_denied: this project is sensitive; only a named approver "
                                                    "(rule migration.approvers) may approve it")
    two_people = _two_people(block, job)
    authors = (job.requested_by, job.changed_by or job.requested_by)  # whoever wrote the plan, not only who asked
    if not all(migration_rules.may_approve(True, author, who, two_people) for author in authors):
        raise HTTPException(status_code=403, detail="policy_denied: nobody approves their own job")
    if not migration_rules.approval_holds(_need(body, "plan_hash"), job.plan_hash):
        raise HTTPException(status_code=409, detail="the plan changed since you read it")
    job.state, job.approved_hash, job.approved_by = "approved", job.plan_hash, who
    _job_audit(db, job, who, "job.approve", {"plan_hash": job.plan_hash})
    await db.commit()
    return _job_out(job)


async def _move_job(db, request: Request, job_id: str, scope: str, allowed: tuple[str, ...], state: str,
                    kind: str) -> tuple[DBMigrationJob, str]:
    tenant_id, who = _allowed(request, scope)
    job = await _job(db, tenant_id, job_id)
    if job.state not in allowed:
        raise HTTPException(status_code=409, detail=f"a {job.state} job cannot be {kind}ed")
    job.state, job.lease_worker, job.lease_until = state, None, None
    if state == "approved":
        job.attempts = 0
    return job, who


@router.post("/api/migration/jobs/{job_id}/reject")
async def reject(job_id: str, request: Request, db=Depends(get_session)):
    job, who = await _move_job(db, request, job_id, "review", ("awaiting_approval",), "rejected", "reject")
    _job_audit(db, job, who, "job.reject")
    await db.commit()
    return _job_out(job)


@router.post("/api/migration/jobs/{job_id}/retry")
async def retry(job_id: str, request: Request, db=Depends(get_session)):
    job, who = await _move_job(db, request, job_id, SCOPE, ("failed",), "approved", "retry")
    _job_audit(db, job, who, "job.retry")
    await db.commit()
    return _job_out(job)


@router.post("/api/migration/jobs/{job_id}/cancel")
async def cancel(job_id: str, request: Request, db=Depends(get_session)):
    job, who = await _move_job(db, request, job_id, SCOPE, ("awaiting_approval", "approved", "running", "failed"),
                               "cancelled", "cancel")
    _job_audit(db, job, who, "job.cancel")
    await db.commit()
    return _job_out(job)


@router.post("/api/migration/lease")
async def take(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """The next job a worker may run, with its connection's secret, or `{"job": null}`."""
    tenant_id, runner = _allowed(request)
    worker, now = _need(body, "worker", _NAME), utcnow_naive()
    due = (await db.execute(
        select(DBMigrationJob, DBMigrationBatch).join(DBMigrationBatch, DBMigrationJob.batch_id == DBMigrationBatch.id)
        .where(DBMigrationJob.tenant_id == tenant_id, DBMigrationJob.state.in_(("approved", "running", "finished")))
        .order_by(DBMigrationJob.created_at).with_for_update(of=DBMigrationJob, skip_locked=True))).all()
    stamp = int(now.timestamp())
    served = {project: int(ts.timestamp()) for project, ts in (await db.execute(
        select(DBMigrationJob.target_project, func.max(DBMigrationEvent.ts))
        .join(DBMigrationEvent, DBMigrationEvent.job_id == DBMigrationJob.id)
        .where(DBMigrationJob.tenant_id == tenant_id, DBMigrationEvent.tenant_id == tenant_id,
               DBMigrationEvent.kind == "job.lease").group_by(DBMigrationJob.target_project))).all()}
    due = sorted(due, key=lambda row: migration_rules.turn_key(
        served.get(row[0].target_project, 0), int(row[0].created_at.timestamp()),
        row[0].plan.get("bytes") if type(row[0].plan.get("bytes")) is int else 0, stamp, OVERDUE_SECONDS))
    live: dict[str, int] = {}
    using: dict[str, int] = {}  # running jobs by the connection they read through
    for job, batch in due:
        if job.state == "running" and job.lease_until and job.lease_until > now:
            live[batch.id] = live.get(batch.id, 0) + 1
            if job.connection:
                using[job.connection] = using.get(job.connection, 0) + 1
    limits = {name: options["max_parallel"] for name, options in (await db.execute(
        select(DBMigrationConnection.name, DBMigrationConnection.options)
        .where(DBMigrationConnection.tenant_id == tenant_id))).all() if (options or {}).get("max_parallel")}
    company = ((await org_rules.of(db, tenant_id)) or {}).get("migration") or {}
    most = company.get("max_jobs")
    where = body.get("region")
    if "regions" in company and not migration_rules.region_allowed(company["regions"], where if isinstance(where, str) else None):
        return {"job": None, "refused": f"this worker's region ({where or 'unknown'}) is not allowed to hold the data"}
    for job, batch in due:
        if job.state == "finished" and not (job.repeat_minutes and job.next_run and job.next_run <= now):
            continue
        holder_until = int(job.lease_until.timestamp()) if job.lease_until else 0
        if migration_rules.lease(job.lease_worker, holder_until, worker, stamp) == migration_rules.REFUSE:
            continue
        if not migration_rules.approval_holds(job.approved_hash, job.plan_hash):
            continue  # pragma: no cover - a changed plan also leaves the approved state
        if not migration_rules.window_open(batch.window_start, batch.window_end, now.hour * 60 + now.minute):
            continue
        if job.lease_worker != worker and live.get(batch.id, 0) >= batch.max_parallel:
            continue
        if job.lease_worker != worker and most and sum(live.values()) >= most:
            continue
        if job.lease_worker != worker and job.approved_by == runner and _two_people(company, job):
            continue  # whoever approved a restricted job does not also run it
        if job.lease_worker != worker and job.connection in limits and using.get(job.connection, 0) >= limits[job.connection]:
            continue
        if job.state == "running" and job.lease_worker != worker and job.attempts >= MAX_ATTEMPTS:
            job.state, job.lease_worker, job.lease_until = "failed", None, None
            _job_audit(db, job, worker, "job.abandoned", {"attempts": job.attempts})
            continue
        found, block = await _refusals(db, job)
        if found:  # the rules changed after the approval: the job waits for a new one
            job.state, job.approved_hash, job.approved_by = "awaiting_approval", None, None
            job.lease_worker, job.lease_until = None, None
            _job_audit(db, job, worker, "job.refused", {"reasons": found})
            continue
        if job.lease_worker != worker or job.state != "running":
            job.attempts = 1 if job.state == "finished" else job.attempts + 1
        job.state, job.lease_worker = "running", worker
        job.lease_until = now + timedelta(seconds=LEASE_SECONDS)
        connection = None
        if job.connection:
            row = await db.get(DBMigrationConnection, (tenant_id, job.connection))
            if row is not None:
                connection = {"name": row.name, "kind": row.kind, "url": row.url, "options": row.options,
                              "secret": decrypt_value(row.secret) if row.secret else ""}
        _job_audit(db, job, worker, "job.lease", {"attempt": job.attempts})
        await db.commit()
        return {"job": _job_out(job), "connection": connection, "lease_seconds": LEASE_SECONDS, "rules": block}
    await db.commit()
    return {"job": None}


async def _held(db, request: Request, job_id: str, body: dict) -> tuple[DBMigrationJob, str]:
    tenant_id, _who = _allowed(request)
    worker = _need(body, "worker", _NAME)
    job = await _job(db, tenant_id, job_id)
    if job.state != "running" or job.lease_worker != worker:
        raise HTTPException(status_code=409, detail="this worker does not hold the job: stop working on it")
    return job, worker


@router.post("/api/migration/jobs/{job_id}/progress")
async def progress(job_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    job, _ = await _held(db, request, job_id, body)
    job.progress = _document(body, "progress")
    job.lease_until = utcnow_naive() + timedelta(seconds=LEASE_SECONDS)
    await db.commit()
    return {"lease_seconds": LEASE_SECONDS}


@router.post("/api/migration/jobs/{job_id}/report")
async def report(job_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    from .services.events import _emit_event

    job, worker = await _held(db, request, job_id, body)
    outcome = _need(body, "outcome")
    if outcome not in ("finished", "failed"):
        raise HTTPException(status_code=422, detail="outcome is finished or failed")
    sent = _document(body, "report")
    await _keep_certificate(db, job, worker, sent.pop("certificate", None))
    job.state, job.report = outcome, sent
    job.lease_worker, job.lease_until = None, None
    job.next_run = utcnow_naive() + timedelta(minutes=job.repeat_minutes) if job.repeat_minutes else None
    _job_audit(db, job, worker, f"job.{outcome}")
    await _emit_event(db, job.target_project, f"migration.{outcome}", {"job": job.id, "source": job.source})
    conflicts, open_points = _count(job.report.get("conflicts")), _count(job.report.get("open"))
    if conflicts:
        _job_audit(db, job, worker, "sync.conflict", {"conflicts": conflicts})
        await _emit_event(db, job.target_project, "sync.conflict", {"job": job.id, "conflicts": conflicts})
    await db.commit()
    text = f"Migration of {job.source} into {job.target_project} {outcome} (job {job.id})."
    if open_points:
        text += f" {open_points} points are still open."
    await alerts.notify(db, job.tenant_id, job.target_project, f"migration_{outcome}", text)
    if conflicts:
        await alerts.notify(db, job.tenant_id, job.target_project, "sync_conflict",
                            f"{conflicts} sync conflicts in {job.target_project} (job {job.id}).")
    return _job_out(job)


async def _keep_certificate(db, job: DBMigrationJob, worker: str, document) -> None:
    """Stores an unchanged, signed certificate and puts its hash into the audit chain; anything else is noted and
    dropped, so a worker cannot fill the list with claims nobody can check."""
    from av_plugin_sdk import certificate as checker

    if document is None:
        return
    problems = checker.check(document)
    if problems:
        _job_audit(db, job, worker, "certificate.refused", {"problems": problems[:5]})
        return
    body = document["body"]
    digest = hashlib.sha256(checker.signed_bytes(body)).hexdigest()
    if await db.get(DBMigrationCertificate, (digest, job.tenant_id)) is None:
        db.add(DBMigrationCertificate(
            id=digest, tenant_id=job.tenant_id, job_id=job.id, project=job.target_project, result=str(body["result"]),
            signer=str(body["signer"]["fingerprint"]), document=document,
            organisation_signature=audit_signing.sign(digest), created_at=utcnow_naive()))
        _job_audit(db, job, worker, "certificate.kept", {"certificate": digest, "result": body["result"]})


def _certificate_out(row: DBMigrationCertificate) -> dict:
    return {"id": row.id, "job": row.job_id, "project": row.project, "result": row.result, "signer": row.signer,
            "organisation_signature": row.organisation_signature, "created_at": row.created_at.isoformat()}


@router.get("/api/migration/certificates")
async def list_certificates(request: Request, db=Depends(get_session)):
    tenant_id, _who = _allowed(request)
    rows = (await db.execute(select(DBMigrationCertificate).where(DBMigrationCertificate.tenant_id == tenant_id)
                             .order_by(DBMigrationCertificate.created_at, DBMigrationCertificate.id))).scalars().all()
    return [_certificate_out(row) for row in rows]


@router.get("/api/migration/certificates/{certificate_id}")
async def show_certificate(certificate_id: str, request: Request, db=Depends(get_session)):
    tenant_id, who = _allowed(request)
    row = await db.get(DBMigrationCertificate, (certificate_id, tenant_id))
    if row is None:
        raise HTTPException(status_code=404, detail="no such certificate")
    _audit(db, who, "migration.certificate.export", tenant_id, {"certificate": certificate_id, "job": row.job_id})
    await db.commit()
    return {**_certificate_out(row), "certificate": row.document}


@router.post("/api/migration/identities", status_code=201)
async def map_identity(request: Request, body: dict = Body(...), db=Depends(get_session)):
    """An admin confirms which AV user a user of the old system is."""
    tenant_id, who = _allowed(request, "admin")
    key = (tenant_id, _need(body, "source", _NAME), _need(body, "foreign_user"))
    username = _need(body, "username")
    row = await db.get(DBMigrationIdentity, key)
    if row is None:
        row = DBMigrationIdentity(tenant_id=key[0], source=key[1], foreign_user=key[2])
        db.add(row)
    row.username, row.confirmed_by = username, who
    _audit(db, who, "migration.identity.map", tenant_id, {"source": key[1], "username": username})
    await db.commit()
    return {"source": key[1], "foreign_user": key[2], "username": username}


@router.get("/api/migration/identities")
async def identities(request: Request, db=Depends(get_session)):
    _, tenant_id, _who = _caller(request)
    rows = (await db.execute(select(DBMigrationIdentity).where(DBMigrationIdentity.tenant_id == tenant_id)
                             .order_by(DBMigrationIdentity.source, DBMigrationIdentity.foreign_user))).scalars().all()
    return [{"source": r.source, "foreign_user": r.foreign_user, "username": r.username,
             "confirmed_by": r.confirmed_by} for r in rows]


def _part(value, key: str, kind: type):
    """`value[key]` when a client's plan holds it in the expected shape, else an empty one."""
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, kind) else kind()


@router.get("/api/migration/dry-run")
async def dry_run(request: Request, db=Depends(get_session)):
    """Every job that has not finished, in the order workers would take them, with size, time, users, rights, region,
    secrets, what stays behind and what the rules say. Nothing is written."""
    _, tenant_id, _who = _caller(request)
    now = int(utcnow_naive().timestamp())
    rows = (await db.execute(select(DBMigrationJob).where(
        DBMigrationJob.tenant_id == tenant_id, DBMigrationJob.state.not_in(("finished", "cancelled", "rejected")))
        .order_by(DBMigrationJob.created_at))).scalars().all()
    rows = sorted(rows, key=lambda j: migration_rules.turn_key(
        0, int(j.created_at.timestamp()), j.plan.get("bytes") if type(j.plan.get("bytes")) is int else 0, now,
        OVERDUE_SECONDS))
    jobs_out = []
    for place, job in enumerate(rows, 1):
        found, _block = await _refusals(db, job)
        size = job.plan.get("bytes")
        row = await db.get(DBMigrationConnection, (tenant_id, job.connection)) if job.connection else None
        members = _part(job.plan, "permissions", list) or _part(job.report, "permissions", list)
        users = [{"user": m["user"], "had": str(m.get("level", ""))} for m in members
                 if isinstance(m, dict) and isinstance(m.get("user"), str)]
        advice = _part(job.plan, "advice", dict)
        seconds = _part(_part(job.plan, "estimate", dict), "seconds", list)
        jobs_out.append({
            "id": job.id, "order": place, "source": job.source, "target_project": job.target_project,
            "owner": job.owner, "state": job.state, "bytes": size if type(size) is int else None,
            "seconds": seconds[-1] if seconds and type(seconds[-1]) is int else None,
            "users": users, "region": (row.options or {}).get("region") if row is not None else None,
            "secrets": str(job.plan.get("on_secret") or "asks"),
            "needs": _part(advice, "needs", list), "stays_behind": _part(advice, "not_taken", list),
            "refusals": found})
    return {"jobs": jobs_out, "bytes": sum(j["bytes"] or 0 for j in jobs_out),
            "size_unknown": sum(j["bytes"] is None for j in jobs_out),
            "seconds": sum(j["seconds"] or 0 for j in jobs_out),
            "time_unknown": sum(j["seconds"] is None for j in jobs_out),
            "users": len({u["user"] for j in jobs_out for u in j["users"]}),
            "refused": sum(bool(j["refusals"]) for j in jobs_out)}


def _whole(value) -> int:
    return value if type(value) is int and value > 0 else 0


@router.get("/api/migration/summary")
async def summary(request: Request, batch: str = "", db=Depends(get_session)):
    """Progress and totals over the organisation's jobs, or one batch of them. A client's numbers are taken as they are."""
    _, tenant_id, _who = _caller(request)
    query = select(DBMigrationJob).where(DBMigrationJob.tenant_id == tenant_id)
    if batch:
        query = query.where(DBMigrationJob.batch_id == batch)
    jobs = (await db.execute(query)).scalars().all()
    states: dict[str, int] = {}
    totals = dict.fromkeys(("bytes", "saved_bytes", "commits", "items", "transferred", "verified", "failed",
                            "unsupported", "referenced", "open"), 0)
    found: dict[str, list] = {}  # digest -> [size, jobs that hold it]
    not_taken: set[str] = set()
    for job in jobs:
        states[job.state] = states.get(job.state, 0) + 1
        report = job.report if isinstance(job.report, dict) else {}
        counts = _part(report, "counts", dict)
        for key in ("bytes", "saved_bytes", "commits", "transferred", "verified", "open"):
            totals[key] += _whole(report.get(key))
        totals["items"] += sum(_whole(n) for n in counts.values())
        for key in ("failed", "unsupported", "referenced"):
            totals[key] += _whole(counts.get(key))
        for digest, size in _part(report, "digests", dict).items():
            found.setdefault(digest, [_whole(size), 0])[1] += 1
        not_taken.update(str(x) for x in _part(_part(job.plan, "advice", dict), "not_taken", list))
    shared = [(size, held) for size, held in found.values() if held > 1]
    across = sum(size * (held - 1) for size, held in shared)
    return {"jobs": len(jobs), "states": states, "done": states.get("finished", 0), **totals,
            "duplicate_files_across_jobs": len(shared), "duplicate_bytes_across_jobs": across,
            "estimated_savings_bytes": totals["saved_bytes"] + across, "unsupported_metadata": sorted(not_taken),
            "remaining_external": totals["referenced"]}


async def _suggestions(db, request: Request, job: DBMigrationJob) -> list[dict]:
    """A role per old user, never more than they had and never more than the caller may grant."""
    held = getattr(request.state, "scopes", None)
    roles = {r.name: r for r in (await db.execute(select(DBRole).where(DBRole.tenant_id.is_(None)))).scalars()}
    grantable = set()
    for level, name in enumerate(migration_rules.ROLE_BY_LEVEL):
        role = roles.get(name) if name else None
        if role is not None:
            wanted = set(role.permissions) - {"read"}
            if "admin" in (held or ["*"]):
                wanted.discard("scim")
            if authz.can_grant(held, wanted):
                grantable.add(level)
    platform = str((job.report or {}).get("platform") or "")
    mapped = {row.foreign_user: row.username for row in (await db.execute(select(DBMigrationIdentity).where(
        DBMigrationIdentity.tenant_id == job.tenant_id, DBMigrationIdentity.source == platform))).scalars()}
    out = []
    listed = (job.report or {}).get("permissions")
    for entry in listed if isinstance(listed, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("user"), str):
            continue
        had = str(entry.get("level", "")).lower()
        role = migration_rules.suggest_role(LEVELS.get(had, 1), grantable)
        out.append({"user": entry["user"], "had": had, "av_user": mapped.get(entry["user"]), "role": role,
                    "unclear": had not in LEVELS})
    return out


@router.get("/api/migration/jobs/{job_id}/permissions")
async def permissions(job_id: str, request: Request, db=Depends(get_session)):
    tenant_id, _who = _allowed(request, "user:write")
    job = await _job(db, tenant_id, job_id)
    return {"job": job.id, "target_project": job.target_project, "owner": job.owner,
            "owner_known": bool((job.report or {}).get("owner")), "suggestions": await _suggestions(db, request, job)}


@router.post("/api/migration/jobs/{job_id}/permissions/apply")
async def apply_permissions(job_id: str, request: Request, body: dict = Body(...), db=Depends(get_session)):
    """Grants the suggested roles on the target project to the mapped AV users; `only` names one old user."""
    tenant_id, who = _allowed(request, "user:write")
    job = await _job(db, tenant_id, job_id)
    granted, skipped = [], []
    for found in await _suggestions(db, request, job):
        if body.get("only") not in (None, found["user"]):
            continue
        user = None
        if found["av_user"]:
            user = (await db.execute(select(DBUser).where(
                DBUser.tenant_id == tenant_id, DBUser.username == found["av_user"],
                DBUser.deleted_at.is_(None)))).scalar_one_or_none()
        if user is None or found["role"] is None:
            skipped.append({"user": found["user"], "why": "no AV user is mapped" if user is None else "no role"})
            continue
        role_id = f"role-{found['role']}"
        have = (await db.execute(select(DBRoleBinding.id).where(
            DBRoleBinding.tenant_id == tenant_id, DBRoleBinding.subject_type == "user",
            DBRoleBinding.subject_id == user.id, DBRoleBinding.role_id == role_id,
            DBRoleBinding.scope_type == "project", DBRoleBinding.scope_id == job.target_project))).first()
        if have is None:
            db.add(DBRoleBinding(id=str(uuid.uuid4()), tenant_id=tenant_id, subject_type="user", subject_id=user.id,
                                 role_id=role_id, scope_type="project", scope_id=job.target_project,
                                 created_by=who, created_at=utcnow_naive()))
            granted.append({"user": found["user"], "av_user": user.username, "role": found["role"]})
    _job_audit(db, job, who, "permissions.apply", {"granted": granted})
    await db.commit()
    return {"granted": granted, "skipped": skipped}


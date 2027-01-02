"""What an organisation reads about its migrations, and what it decides from that: certificates, matched users, the
dry run, the summary and the suggested roles."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select

from av_integrations.rules import organisation as migration_rules
from av_server import authz
from av_server.audit import audit as _audit
from av_server.callers import caller as _caller
from av_server.database import get_session
from av_server.models import (DBMigrationCertificate, DBMigrationConnection, DBMigrationIdentity, DBMigrationJob, DBRole,
                              DBRoleBinding, DBUser, utcnow_naive)
from av_server.workload import _NAME, _need

from .migration import LEVELS, OVERDUE_SECONDS, _allowed, _job, _job_audit, _refusals

router = APIRouter()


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


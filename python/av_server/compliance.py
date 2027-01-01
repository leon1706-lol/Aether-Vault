"""The compliance evidence pack: one signed ZIP with the workspace's audit trail, lineage, approvals and access list.

The signature over the whole archive sits in the ZIP comment, so any changed byte fails verification."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select

from . import audit_signing, authz, org_rules, plan_state
from av_core.audit_chain import compute_chain_hash
from .database import get_session, system_session_factory
from .models import (DBApiToken, DBAuditLog, DBCommit, DBCritique, DBEvent, DBLegalHold, DBMigrationCertificate, DBMigrationJob, DBReview,
                     DBRole, DBRoleBinding, DBRun, DBUser, DEFAULT_TENANT_ID, utcnow_naive)

router = APIRouter()
MARK = "av-evidence-v1"
STATEMENT = ("This is evidence taken from the registry. It is not a certification and makes no claim that any "
             "law or standard is met.")


def seal(files: dict[str, bytes]) -> bytes | None:
    """The signed archive, or None when the server has no audit signing key."""
    audit_signing.ensure_keypair()
    public = audit_signing.public_key_hex()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    body = buffer.getvalue()  # ends with the comment length, still zero
    signature = audit_signing.sign(hashlib.sha256(body).hexdigest())
    if not public or not signature:
        return None
    comment = f"{MARK}:{public}:{signature}".encode()
    return body[:-2] + len(comment).to_bytes(2, "little") + comment


def _json(value) -> bytes:
    return json.dumps(value, indent=1, sort_keys=True, default=str).encode()


def _row(obj, *fields) -> dict:
    return {f: (v.isoformat() if hasattr(v := getattr(obj, f), "isoformat") else v) for f in fields}


async def audit_rows(db, tenant_id: str) -> list[dict]:
    """This tenant's rows, each with the hash it follows (the chain spans all tenants, so `db` must see them all)."""
    chained = select(DBAuditLog.id, func.lag(DBAuditLog.chain_hash).over(order_by=DBAuditLog.id).label("prev")).subquery()
    result = await db.execute(select(DBAuditLog, chained.c.prev).join(chained, chained.c.id == DBAuditLog.id)
                              .where(DBAuditLog.tenant_id == tenant_id).order_by(DBAuditLog.id))
    return [{**_row(a, "id", "ts", "username", "action", "project_id", "details", "status_code", "chain_hash",
                    "signature"), "prev_hash": a.pruned_prev or prev} for a, prev in result.all()]


def broken_row(rows: list[dict]) -> int | None:
    for r in rows:
        if compute_chain_hash(r["prev_hash"], r["ts"], r["username"], r["action"], r["project_id"],
                              r["status_code"], r["details"]) != r["chain_hash"]:
            return r["id"]
    return None


async def collect(db, tenant_id: str, who: str) -> dict[str, bytes]:
    async def rows(model, *extra, order=None) -> list:
        query = select(model).where(model.tenant_id == tenant_id, *extra)
        return list((await db.execute(query.order_by(order if order is not None else model.id))).scalars())

    async with system_session_factory() as system:
        system.info["bypass_rls"] = True
        audit = await audit_rows(system, tenant_id)
    commits = [_row(c, "hash", "project_id", "parent_hash", "extra_parents", "author", "message", "timestamp",
                    "metrics", "signature") for c in await rows(DBCommit, order=DBCommit.timestamp)]
    runs = [_row(r, "id", "project_id", "name", "kind", "status", "parent_run_id", "created_by", "created_at",
                 "completed_at") for r in await rows(DBRun, order=DBRun.created_at)]
    reviews = [_row(r, "id", "project_id", "target_type", "target_id", "reviewer", "decision", "comment",
                    "created_at") for r in await rows(DBReview, order=DBReview.created_at)]
    critiques = [_row(c, "id", "project_id", "target_type", "target_id", "author", "objection", "status",
                      "resolution", "created_at") for c in await rows(DBCritique, order=DBCritique.created_at)]
    promotions = [_row(e, "id", "ts", "project_id", "payload")
                  for e in await rows(DBEvent, DBEvent.kind.like("%promotion%"))]
    users = [_row(u, "username", "email", "status", "source", "created_at", "last_login_at", "deleted_at")
             for u in await rows(DBUser, order=DBUser.username)]
    roles = {r.id: r for r in (await db.execute(select(DBRole))).scalars()}
    bindings = [{**_row(b, "subject_type", "subject_id", "scope_type", "scope_id", "created_by", "created_at"),
                 "role": roles[b.role_id].name if b.role_id in roles else b.role_id,
                 "permissions": roles[b.role_id].permissions if b.role_id in roles else None}
                for b in await rows(DBRoleBinding)]
    tokens = [_row(t, "name", "prefix", "user_id", "scopes", "expires_at", "last_used_at", "created_at", "revoked_at")
              for t in await rows(DBApiToken, order=DBApiToken.created_at)]

    holds = [_row(h, "project_id", "reason", "set_by", "created_at", "released_at", "released_by", "release_reason")
             for h in await rows(DBLegalHold)]
    migrations = [_row(j, "id", "batch_id", "source", "target_project", "owner", "state", "plan_hash", "requested_by",
                       "approved_by", "report", "created_at") for j in await rows(DBMigrationJob, order=DBMigrationJob.created_at)]
    certificates = [{**_row(c, "id", "job_id", "project", "result", "signer", "organisation_signature", "created_at"),
                     "certificate": c.document}
                    for c in await rows(DBMigrationCertificate, order=DBMigrationCertificate.created_at)]

    broken = broken_row(audit)
    counts = {"audit_entries": len(audit), "commits": len(commits), "runs": len(runs), "reviews": len(reviews),
              "promotions": len(promotions), "users": len(users), "tokens": len(tokens), "holds": len(holds),
              "migrations": len(migrations), "certificates": len(certificates)}
    summary = {"workspace": tenant_id, "generated_at": utcnow_naive().isoformat(), "generated_by": who,
               "audit_chain_ok": broken is None, "audit_chain_broken_at": broken, "counts": counts,
               "statement": STATEMENT}
    text = "\n".join(["Aether-Vault evidence pack", f"Workspace: {tenant_id}",
                      f"Generated: {summary['generated_at']} by {who}",
                      "Audit chain: " + ("intact" if broken is None else f"BROKEN at entry {broken}"),
                      *(f"{k.replace('_', ' ')}: {v}" for k, v in counts.items()), "", STATEMENT, ""])
    return {"summary.json": _json(summary), "summary.txt": text.encode(),
            "audit.jsonl": "".join(json.dumps(r, sort_keys=True) + "\n" for r in audit).encode(),
            "lineage.json": _json({"commits": commits, "runs": runs}),
            "approvals.json": _json({"reviews": reviews, "critiques": critiques, "promotions": promotions,
                                     "company_rules": await org_rules.of(db, tenant_id)}),
            "access.json": _json({"users": users, "role_bindings": bindings, "tokens": tokens}),
            "holds.json": _json(holds), "migrations.json": _json(migrations),
            "certificates.json": _json(certificates)}


def _audit(db, who: str, action: str, tenant_id: str, details: dict) -> None:
    db.add(DBAuditLog(username=who, action=action, details=details, status_code=200, tenant_id=tenant_id,
                      ts=utcnow_naive()))


@router.post("/api/compliance/export")
async def export(request: Request, db=Depends(get_session)):
    principal = getattr(request.state, "principal", None)
    tenant_id = principal.tenant_id if principal and principal.tenant_id else DEFAULT_TENANT_ID
    who = principal.username if principal and principal.username else "anonymous"
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise HTTPException(status_code=403, detail="scope_denied: admin is required")
    await plan_state.require_feature(db, tenant_id, "compliance_pack", principal.platform_role if principal else None)
    pack = seal(await collect(db, tenant_id, who))
    if pack is None:
        raise HTTPException(status_code=409, detail="signing_not_configured: set AV_AUDIT_SIGNING_KEY_PATH on the server")
    _audit(db, who, "compliance.export", tenant_id, {"sha256": hashlib.sha256(pack).hexdigest()})
    await db.commit()
    return Response(pack, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="av-evidence.zip"'})

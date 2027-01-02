"""`/api/licenses`: redeem a key for a workspace, list and remove it, and download a key for one's own server."""
from __future__ import annotations

import os
import re
import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select, update

from av_core import license_check
from av_core import pricing
from av_areas.accounts.server import accounts
from av_server import access, authz, plan_state
from av_server.models import DBAccount, DBLicense, DBPriceBook, DBSession, DEFAULT_TENANT_ID, utcnow_naive

router = APIRouter()
_OWN_SERVER_EXTRA = timedelta(days=14)


def _workspace(request: Request) -> str:
    """The caller's workspace; redeeming and removing need its `admin` scope."""
    if not authz.has_scope(getattr(request.state, "scopes", None), "admin"):
        raise accounts._fail(403, "scope_denied", required_scope="admin")
    principal = getattr(request.state, "principal", None)
    return (principal.tenant_id if principal else None) or DEFAULT_TENANT_ID


async def _require_verified_account(request: Request, db) -> None:
    """A person signed in with an account needs a proven address; server tokens are not accounts."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return
    from av_server import identity

    account_id = (await db.execute(select(DBSession.account_id).where(
        DBSession.token_hash == identity.hash_token(token)))).scalar_one_or_none()
    account = await db.get(DBAccount, account_id) if account_id else None
    if account is not None:
        accounts.require_verified(account)


def _row_out(row: DBLicense) -> dict:
    return {"license_id": row.license_id, "firm": row.firm, "plan": row.plan, "users": row.users,
            "starts_at": row.starts_at.isoformat(), "ends_at": row.ends_at.isoformat(),
            "revoked": row.revoked_at is not None}


@router.get("/api/licenses")
async def list_licenses(request: Request, db=Depends(accounts.system_db)):
    tenant_id = _workspace(request)
    rows = (await db.execute(select(DBLicense).where(DBLicense.tenant_id == tenant_id)
                             .order_by(DBLicense.ends_at.desc()))).scalars().all()
    return [_row_out(row) for row in rows]


@router.post("/api/licenses/redeem")
async def redeem(request: Request, db=Depends(accounts.system_db)):
    tenant_id = _workspace(request)
    await _require_verified_account(request, db)
    body = await accounts._body(request)
    key = accounts._text(body, "key", limit=4000)
    devices = tuple(str(body[name]) for name in ("machine_hash", "mac_hash") if body.get(name))
    try:
        found = license_check.verify(key, utcnow_naive(), devices)
    except license_check.LicenseError as exc:
        raise accounts._fail(422, "invalid_license", reason=exc.reason)
    catalog = pricing.load_catalog()
    if found["plan"] not in catalog["plans"]:
        raise accounts._fail(422, "invalid_license", reason="malformed")
    if await db.get(DBPriceBook, f"license_revoked:{found['id']}") is not None:
        raise accounts._fail(422, "invalid_license", reason="revoked")
    rows = (await db.execute(select(DBLicense).where(DBLicense.license_id == found["id"]))).scalars().all()
    if any(row.tenant_id != tenant_id for row in rows):
        raise accounts._fail(409, "license_in_use")
    row = rows[0] if rows else DBLicense(tenant_id=tenant_id, license_id=found["id"])
    row.firm, row.plan, row.users, row.key_text = found["firm"][:200], found["plan"], found["users"], key
    row.starts_at, row.ends_at, row.revoked_at = found["starts_at"], found["ends_at"], None
    db.add(row)
    await db.flush()
    await plan_state.apply(db, tenant_id)
    accounts._audit(db, None, "license.redeem", tenant_id, {"license_id": found["id"], "plan": found["plan"]})
    await db.commit()
    return _row_out(row)


@router.delete("/api/licenses/{license_id}")
async def remove(license_id: str, request: Request, db=Depends(accounts.system_db)):
    tenant_id = _workspace(request)
    result = await db.execute(delete(DBLicense).where(DBLicense.tenant_id == tenant_id,
                                                      DBLicense.license_id == license_id))
    if not result.rowcount:
        raise accounts._fail(404, "not_found")
    await plan_state.apply(db, tenant_id)
    accounts._audit(db, None, "license.remove", tenant_id, {"license_id": license_id})
    await db.commit()
    return {"removed": license_id}


@router.post("/api/licenses/revoke", dependencies=[Depends(access.require_platform("admin"))])
async def revoke(request: Request, db=Depends(accounts.system_db)):
    """Stops the key on this server. A server that never asks cannot be reached; keys run a year at most."""
    license_id = accounts._text(await accounts._body(request), "license_id", limit=64)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", license_id):
        raise accounts._fail(422, "invalid_field", field="license_id")
    marker = f"license_revoked:{license_id}"
    if await db.get(DBPriceBook, marker) is None:
        db.add(DBPriceBook(key=marker, data={"at": utcnow_naive().isoformat()}))
    tenants = (await db.execute(select(DBLicense.tenant_id).where(DBLicense.license_id == license_id))).scalars().all()
    await db.execute(update(DBLicense).where(DBLicense.license_id == license_id).values(revoked_at=utcnow_naive()))
    for tenant_id in tenants:
        await plan_state.apply(db, tenant_id)
    accounts._audit(db, None, "license.revoke", None, {"license_id": license_id, "workspaces": len(tenants)})
    await db.commit()
    return {"revoked": license_id, "workspaces": len(tenants)}


def signing_key() -> tuple[str, object] | None:
    """(key id, private key) from `AV_LICENSE_SIGNING_KEY`, the PEM file the cloud signs customers' keys with."""
    path = os.environ.get("AV_LICENSE_SIGNING_KEY")
    if not path or not Path(path).exists():
        return None
    from cryptography.hazmat.primitives import serialization

    private = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    known = [kid for kid, value in license_check.public_keys().items() if value == public]
    return (known[0], private) if known else None


@router.post("/api/licenses/download")
async def download(request: Request, db=Depends(accounts.system_db)):
    """A key for the customer's own server, valid until the paid month ends plus 14 days."""
    from av_areas.accounts.server.billing import service as billing_service

    tenant_id = _workspace(request)
    row = await billing_service.current_subscription(db, tenant_id)
    if row is None or row.status != "active" or row.period_end is None:
        raise accounts._fail(409, "no_subscription")
    signer = signing_key()
    if signer is None:
        raise accounts._fail(503, "license_signing_not_configured")
    key_id, private = signer
    now = utcnow_naive()
    end = min(row.period_end + _OWN_SERVER_EXTRA, now + timedelta(days=license_check.MAX_DAYS))
    payload = license_check.build_payload(
        key_id=key_id, license_id=f"sub-{secrets.token_hex(8)}", plan=row.plan, users=row.users,
        firm=(row.company or {}).get("name") or "Aether-Vault customer",
        features=pricing.features_of(row.plan), start=now - timedelta(minutes=5), end=end)
    accounts._audit(db, None, "license.download", tenant_id, {"license_id": payload["id"]})
    await db.commit()
    return {"key": license_check.sign(payload, private), "ends_at": payload["end"]}
